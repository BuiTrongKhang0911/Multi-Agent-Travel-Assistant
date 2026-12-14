"""Label matching and runtime creation of new labels.

Known tags are answered from precomputed data (taxonomy labels for sights, catalogue labels for
hotels and rooms). A new tag is created once and then reused by every later request:
  1. map it to an existing tag when one of its synonyms already exists;
  2. Gemini labels EVERY POI of the target role D/S/U, in batches;
     for lodging it may also name the room options the criterion is specific to;
  3. D needs a verbatim evidence quote and agreement of a second Gemini pass, otherwise it becomes S;
  4. POIs Gemini never answered for (after one retry) are stored as '?' (unknown): requirements that use the
     tag exclude them instead of guessing;
  5. the tag, its definition hash and its coverage are stored in MongoDB.
Matching uses D only, for count/only/avoid alike (S = related but not the main experience).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
from collections import Counter
from contextlib import closing
from itertools import islice
from datetime import date

from travel_agent.planning.kb import areas
from travel_agent.planning.text import ascii_slug, norm

ROLE_OF_TARGET = {'sight': 'sightseeing', 'meal': 'food', 'hotel': 'lodging'}
MATCH_RELATIONS = ('D',)          # relations that satisfy a filter, also for avoid (project decision)
UNKNOWN = '?'                     # Gemini gave no answer for this POI
BATCH_SIZE = 25
DESCRIPTION_CHARS = 900
ROOM_KEY = '#r'                   # runtime label key of a room option: f'{poi_id}#r{index}'
POI_EVIDENCE_FIELDS = ('facilities', 'activities')


# --------------------------------------------------------------------------------------------- matching

def runtime_key_for_target(store, target, key):
    """Resolve a runtime key only when the target has no built-in with that name."""
    builtin = store.builtin_tags(target)
    canonical = store.runtime_tag_aliases.get(key, key)
    if key in builtin or canonical in builtin:
        return None
    info = store.runtime_tags.get(canonical)
    if info and info.get('role') == ROLE_OF_TARGET[target]:
        return canonical
    return None


def tag_info(store, target, key):
    builtin = store.builtin_tags(target)
    if key in builtin:
        return builtin[key]
    canonical = runtime_key_for_target(store, target, key)
    return store.runtime_tags[canonical] if canonical else {}


def runtime_tags_for_target(store, target):
    return {key: info for key, info in store.runtime_tags.items()
            if runtime_key_for_target(store, target, key)}


def tag_keys(store, target, *, include_aliases=True):
    known = set(store.builtin_tags(target)) | runtime_tags_for_target(store, target).keys()
    if include_aliases:
        known.update(alias for alias in store.runtime_tag_aliases if runtime_key_for_target(store, target, alias))
    return known


def display_name(key, info):
    return info.get('name_vi') or next(iter(info.get('vi') or ()), key.replace('_', ' '))


def room_labels(room):
    """tag -> relation stored on a room option (a `costs[i]` entry of type room)."""
    return {l['tag']: l['relation'] for l in ((room or {}).get('room') or {}).get('labels') or []}


def room_index(poi, room):
    """Index of a room option in poi.rooms; plans may carry a copy of the room dict, so compare content."""
    if room is None:
        return None
    for i, r in enumerate(poi.rooms):
        if r is room or (r.get('description') == room.get('description') and r.get('room') == room.get('room')):
            return i
    return None


def hotel_relation(store, poi, tag, room=None):
    """Relation of a lodging tag for a hotel and an optional room option.
    Built-in room tags live on the room. Runtime tags live on the hotel, unless Gemini marked the criterion as
    room-specific for this hotel; then the chosen room option decides."""
    info = store.hotel_tags.get(tag)
    if info is not None and info['scope'] == 'room':
        return room_labels(room).get(tag)
    per_room = (getattr(poi, 'runtime_rooms', None) or {}).get(tag)
    if per_room and room is not None:
        idx = room_index(poi, room)
        return per_room.get(idx, 'U') if poi.labels.get(tag) != UNKNOWN else UNKNOWN
    return poi.labels.get(tag)


def hotel_tag_ok(store, poi, tag, room=None):
    return hotel_relation(store, poi, tag, room) in MATCH_RELATIONS


def _combine(flt, hits):
    return not hits or (all(hits) if flt.get('match') == 'all' else any(hits))


def _tags(flt):
    return list((flt or {}).get('tags') or []) + [t['key'] for t in (flt or {}).get('new_tags') or []]


def matches(store, target, poi, flt, *, relations=MATCH_RELATIONS, resolved=None, room=None):
    """Match an optional administrative area and names, tags or dish criteria."""
    flt = flt or {}
    if flt.get('area') and areas.membership(flt['area'], poi) is not True:
        return False
    resolved = resolved or {}
    hits = [poi.id in resolved.get(name, ()) for name in flt.get('names') or []]
    if target == 'hotel':
        hits.extend(hotel_relation(store, poi, tag, room) in relations for tag in _tags(flt))
    else:
        hits.extend(poi.labels.get(tag) in relations for tag in _tags(flt))
    dishes = set(poi.dish_tags)
    hits.extend(bool(dishes & store.dishes_in(dish)) for dish in flt.get('dishes') or [])
    return _combine(flt, hits)


def unknown(store, target, poi, flt, room=None):
    """True when a tag of the filter has no answer for this POI ('?'): the match cannot be decided."""
    area = (flt or {}).get('area')
    if area:
        inside = areas.membership(area, poi)
        if inside is not True:
            return inside is None
    for tag in _tags(flt):
        rel = hotel_relation(store, poi, tag, room) if target == 'hotel' else poi.labels.get(tag)
        if rel == UNKNOWN:
            return True
    return False


def matches_onsite(store, poi, flt):
    """Onsite meals can satisfy dish criteria supported by the onsite dining record."""
    flt = flt or {}
    if flt.get('area') and areas.membership(flt['area'], poi) is not True:
        return False
    dishes = set((poi.raw.get('onsite_dining') or {}).get('dish_tags') or [])
    hits = [bool(dishes & store.dishes_in(dish)) for dish in flt.get('dishes') or []]
    if flt.get('match') == 'all' and any(flt.get(k) for k in ('tags', 'names', 'new_tags', 'zones')):
        return False
    return _combine(flt, hits) if hits else not any(
        flt.get(k) for k in ('tags', 'names', 'new_tags', 'zones'))


# --------------------------------------------------------------------------------------------- new tags

def definition_hash(new_tag):
    text = json.dumps({'definition': norm(new_tag.get('definition')),
                       'vi': sorted(norm(v) for v in new_tag.get('vi') or [])}, ensure_ascii=False)
    return hashlib.sha256(text.encode('utf-8')).hexdigest()[:12]


LABEL_PROMPT = ('Bạn gán nhãn địa điểm du lịch TP.HCM. Với nhãn được định nghĩa bên dưới, đọc dữ liệu TỪNG địa điểm '
                'và trả về JSON {"labels": [{"_id": ..., "relation": "D"|"S"|"U", "evidence": "..."}]} có đủ mọi _id được cung cấp. Sao chép chính xác giá trị _id. '
                'D = trải nghiệm chính hoặc đặc điểm chắc chắn đúng với nhãn; S = có liên quan nhưng chỉ là phụ; '
                'U = không có hoặc không đủ bằng chứng. Dùng facilities cho tiện ích và activities cho hoạt động, '
                'giữ phạm vi và điều kiện của mỗi mã, ví dụ hoạt động theo lịch. evidence là đoạn trích NGUYÊN VĂN '
                'tối đa 20 từ từ tên, loại hoặc mô tả, hay đúng một mã từ facilities hoặc activities. '
                'Để rỗng khi U. Chỉ dựa vào dữ liệu được gửi, không đoán.')
LODGING_NOTE = (' Với khách sạn có danh sách rooms: nếu nhãn nói về hạng phòng (view, loại giường, tiện ích trong phòng) '
                'thì thêm "rooms": [chỉ số room mà description hoặc facilities của chính phòng đó xác nhận]; bỏ trường rooms khi nhãn nói về cả cơ sở.')
CHECK_PROMPT = ('Bạn kiểm tra lại nhãn đã gán. Với mỗi địa điểm được gán D, đọc dữ liệu và trả về JSON '
                '{"checks": [{"_id": ..., "agree": true|false}]}. Chỉ đồng ý khi dữ liệu thật sự cho thấy nhãn đúng '
                'là trải nghiệm chính hoặc đặc điểm chắc chắn. Dùng cả facilities và activities làm bằng chứng, '
                'giữ phạm vi và điều kiện của mỗi mã.')


def _item(p, lodging):
    item = {'_id': p.id, 'name': p.name, 'category': p.category or '',
            'description': (p.raw.get('description') or '')[:DESCRIPTION_CHARS]}
    for field in POI_EVIDENCE_FIELDS:
        values = p.raw.get(field)
        if isinstance(values, list):
            item[field] = [value for value in values if isinstance(value, str)]
    if lodging and p.rooms:
        item['rooms'] = [{'index': i, 'description': (r.get('description') or '')[:200],
                          'facilities': (r.get('room') or {}).get('facilities') or []} for i, r in enumerate(p.rooms)]
    return item


def evidence_ok(evidence, item):
    """Accept a quote from the text or a complete facility or activity code."""
    quote = norm(evidence).strip(' ."\'“”')
    if len(quote) < 2:
        return False
    if any(quote == norm(value) for field in POI_EVIDENCE_FIELDS for value in item.get(field, ())):
        return True
    if any(quote == norm(code) for room in item.get('rooms', ()) for code in room.get('facilities', ())):
        return True
    text = norm(' '.join([item['name'], item['category'], item['description'],
                          *(r['description'] for r in item.get('rooms') or [])]))
    return quote in text


async def _label_batch(llm, definition, items, lodging, key):
    system = LABEL_PROMPT + (LODGING_NOTE if lodging else '')
    try:
        out = await llm.json(system, json.dumps({'label': definition, 'places': items}, ensure_ascii=False),
                             purpose=f'label_new_tag:{key}', temperature=0)
    except Exception:          # one failed batch must not lose the others; its POIs are retried below
        return {}
    known = {i['_id']: i for i in items}
    result = {}
    for x in (out or {}).get('labels', []) if isinstance(out, dict) else []:
        identity = (x.get('_id') or x.get('id')) if isinstance(x, dict) else None
        if identity not in known or x.get('relation') not in ('D', 'S', 'U'):
            continue
        rel = x['relation']
        if rel == 'D' and not evidence_ok(x.get('evidence') or '', known[identity]):
            rel = 'S'
        rooms = x.get('rooms') or [] if lodging else []
        options = known[identity].get('rooms', [])
        if not isinstance(rooms, list) or any(type(i) is not int or not 0 <= i < len(options) for i in rooms):
            continue  # Retry an invalid room reference instead of applying it to the whole hotel.
        rooms = list(dict.fromkeys(rooms))
        result[identity] = {'relation': rel, 'rooms': rooms}
    return result


async def _check(llm, definition, items, key):
    if not items:
        return set()
    try:
        out = await llm.json(CHECK_PROMPT, json.dumps({'label': definition, 'places': items}, ensure_ascii=False),
                             purpose=f'check_new_tag:{key}', temperature=0)
    except Exception:
        return set()
    return {c.get('_id') or c.get('id') for c in (out or {}).get('checks', []) if isinstance(c, dict) and c.get('agree')}


async def _classify_batch(llm, definition, items, lodging, key):
    decided = await _label_batch(llm, definition, items, lodging, key)
    missing = [item for item in items if item['_id'] not in decided]
    for offset in range(0, len(missing), BATCH_SIZE):
        decided.update(await _label_batch(llm, definition, missing[offset:offset + BATCH_SIZE], lodging, key))
    d_items = [item for item in items if decided.get(item['_id'], {}).get('relation') == 'D']
    agreed = await _check(llm, definition, d_items, key)
    for poi_id, result in decided.items():
        if result['relation'] == 'D' and poi_id not in agreed:
            result['relation'] = 'S'
    return decided


async def label_pool(llm, definition, pool, lodging, key, *, batch_size=BATCH_SIZE):
    """Keep only one batch of POI evidence per configured worker in flight."""
    decided = {}
    width = batch_size * getattr(llm, 'concurrency', 1)
    for offset in range(0, len(pool), width):
        end = min(offset + width, len(pool))
        batches = (
            [_item(poi, lodging) for poi in pool[start:start + batch_size]]
            for start in range(offset, end, batch_size)
        )
        results = await asyncio.gather(*(
            _classify_batch(llm, definition, items, lodging, key) for items in batches
        ))
        for batch in results:
            decided.update(batch)
    return decided


def _flatten(decided, pool):
    """Runtime label records: D/S per answered POI, '?' for unanswered POIs, D per named room option.
    The caller writes 'U' for the remaining POIs so the coverage of the tag can be read back."""
    out = {}
    for p in pool:
        x = decided.get(p.id)
        if x is None:
            out[p.id] = UNKNOWN
            continue
        if x['relation'] in ('D', 'S'):
            out[p.id] = x['relation']
        if x['relation'] == 'D':
            for idx in x['rooms']:
                if 0 <= idx < len(p.rooms):
                    out[f'{p.id}{ROOM_KEY}{idx}'] = 'D'
    return out


async def complete_runtime_tags(store, llm, target, keys):
    """Finish the role-wide coverage of requested tags imported or only partly labelled."""
    role = ROLE_OF_TARGET.get(target)
    canonical_keys = (runtime_key_for_target(store, target, key) for key in keys)
    for key in dict.fromkeys(canonical_keys):
        info = store.runtime_tags.get(key)
        if not info or info.get('role') != role:
            continue
        repo = store.label_repository
        if hasattr(repo, 'role_size'):
            if info.get('coverage') == 'full' and info.get('pool_size') == repo.role_size(role):
                continue
        else:
            covered = store.runtime_coverage(key)
            if all(poi.id in covered for poi in store.by_role(role, schedulable=False)):
                continue
        await ensure_tag(store, llm, target, {'key': key, **info})


async def ensure_tag(store, llm, target, new_tag):
    """Reuse a shared label or evaluate it against every POI of its role."""
    if target == 'meal' and new_tag['key'] in store.food_aliases:
        return store.food_aliases[new_tag['key']]
    if llm is None:
        return new_tag['key']
    if new_tag['key'] in store.builtin_tags(target):
        return new_tag['key']
    if store.label_repository is None:
        raise RuntimeError('Runtime labelling requires a shared label repository.')
    async with store.label_repository.turn() as owner:
        store.reload_runtime()
        return await _ensure_tag(store, llm, target, new_tag, owner)


def _runtime_key(store, role, new_tag):
    requested = store.runtime_tag_aliases.get(new_tag['key'], new_tag['key'])
    definition = norm(new_tag.get('definition')).rstrip('.?!')
    candidates = dict.fromkeys((requested, *store.runtime_tags))
    for key in candidates:
        info = store.runtime_tags.get(key)
        if not info or info.get('role') != role:
            continue
        definitions = [info.get('definition'), *(info.get('definition_aliases') or ())]
        if definition and any(definition == norm(value).rstrip('.?!') for value in definitions):
            return key

    occupied = set(store.runtime_tags) | set(store.runtime_tag_aliases) | set(store.taxonomy) | set(store.hotel_tags)
    if requested not in occupied:
        return requested
    qualifier = ascii_slug(display_name(requested, new_tag), limit=36)
    if not qualifier or qualifier == requested:
        qualifier = ascii_slug(new_tag.get('definition'), limit=36)
    key = f'{requested[:38].rstrip("_")}_{qualifier or role}'
    candidate = key
    index = 2
    while candidate in occupied:
        candidate = f'{key}_{index}'
        index += 1
    return candidate


async def _ensure_tag(store, llm, target, new_tag, owner):
    role = ROLE_OF_TARGET[target]
    builtin = store.builtin_tags(target)
    synonyms = {}
    for builtin_key, info in builtin.items():
        for phrase in (builtin_key.replace('_', ' '), *(info.get('vi') or ())):
            synonyms.setdefault(norm(phrase), builtin_key)
    phrases = [new_tag['key'].replace('_', ' '), display_name(new_tag['key'], new_tag), *(new_tag.get('vi') or ())]
    for phrase in phrases:
        hit = synonyms.get(norm(phrase))
        if hit:
            return hit
    key = _runtime_key(store, role, new_tag)
    digest = definition_hash(new_tag)
    previous = store.runtime_tags.get(key) or {}
    name_vi = display_name(key, previous or new_tag)
    description = previous.get('definition') or new_tag.get('definition')
    aliases = list(dict.fromkeys([*(previous.get('vi') or ()), *(new_tag.get('vi') or ())]))
    definition = {'key': key, 'name_vi': name_vi, 'vi': aliases, 'definition': description}
    repo = store.label_repository
    tag_info = {**previous, 'name_vi': name_vi, 'vi': aliases, 'definition': description,
                'definition_hash': previous.get('definition_hash') or digest, 'group': 'runtime', 'role': role,
                'source': 'llm_runtime', 'validated_by': 'llm',
                'created_at': previous.get('created_at') or date.today().isoformat()}

    if hasattr(repo, 'remaining_batches'):
        pool_size = repo.role_size(role)
        if previous.get('coverage') == 'full' and previous.get('pool_size') == pool_size:
            return key
        worker = store.label_worker_factory(llm) if store.label_worker_factory else llm
        await _stream_label_job(repo, worker, key, role, definition, tag_info, pool_size, owner)
    else:
        pool = store.by_role(role, schedulable=False)
        known = store.runtime_coverage(key)
        todo = [poi for poi in pool if poi.id not in known]
        if previous and not todo and previous.get('coverage') == 'full':
            return key
        worker = store.label_worker_factory(llm) if store.label_worker_factory else llm
        decided = await label_pool(worker, definition, todo, role == 'lodging', key)
        records = _batch_records(decided, todo)
        counts = Counter(relation for ref, relation in records.items() if ROOM_KEY not in ref)
        repo.save(key, _job_result(tag_info, len(pool), counts, len(records) - len(todo)), records, owner=owner)
    store.reload_runtime()
    return key


def _batch_records(decided, pool):
    flat = _flatten(decided, pool)
    records = {poi.id: flat.get(poi.id, 'U') for poi in pool}
    records.update({ref: relation for ref, relation in flat.items() if ROOM_KEY in ref})
    return records


def _job_result(info, pool_size, counts, room_count):
    return {**info, 'pool_size': pool_size,
            'coverage': 'partial' if counts[UNKNOWN] else 'full',
            'last_run': {'labeled': sum(counts.values()), 'D': counts['D'], 'S': counts['S'], 'U': counts['U'],
                         'unknown': counts[UNKNOWN], 'room_specific': room_count}}


async def _stream_label_job(repo, worker, key, role, definition, info, pool_size, owner):
    from travel_agent.planning.kb.store import Poi

    repo.start(key, info, owner=owner)
    lodging = role == 'lodging'

    async def classify(batch):
        pool = [Poi({**row, '_id': identity, 'planning_role': role}) for identity, row in batch]
        decided = await _classify_batch(worker, definition, [_item(poi, lodging) for poi in pool], lodging, key)
        return _batch_records(decided, pool)

    with closing(repo.remaining_batches(key, role, BATCH_SIZE)) as batches:
        while wave := list(islice(batches, getattr(worker, 'concurrency', 1))):
            for result in await asyncio.gather(*(classify(batch) for batch in wave)):
                # Save progress while the catalogue cursor remains open. A rerun skips committed D/S/U rows.
                repo.save_batch(key, result, owner=owner)
    counts, room_count = repo.assignment_counts(key)
    counts[UNKNOWN] += max(0, pool_size - sum(counts.values()))
    repo.finish(key, _job_result(info, pool_size, counts, room_count), owner=owner)
