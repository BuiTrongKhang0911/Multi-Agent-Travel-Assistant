"""Trip specification produced by the planner LLM and its validation.

A spec is a plain dict (JSON friendly) with this shape:
{
  "core": {"city", "days", "start_weekday", "start_date", "party": {"adults", "children": [{"age", "height_cm"}],
           "seniors", "students"}, "arrival_time", "departure_time", "day_start", "day_end", "pace"},
  "requirements": [{"id", "kind": "hard"|"soft", "priority": 1-3, "template", "params", "source_text"}],
  "unsupported": [{"source_text", "reason"}],
  "ambiguities": [{"about", "chosen", "question"}],
  "missing": ["days" | "start_weekday" | "party"]
}
"""
from __future__ import annotations

import re
from datetime import date

from travel_agent.planning import config
from travel_agent.shared.labels import tagging as labels
from travel_agent.planning.spec.templates import (HARD_ONLY, MEAL_KINDS, SOFT_ONLY, TEMPLATES)
from travel_agent.planning.text import fold, norm

TICKET_ZONES = {'khu_nuoc', 'khu_kho'}
CLOCK = re.compile(r'^([01]\d|2[0-3]):[0-5]\d$')
# Clauses with a STRONG cue are requirements: they must be covered by a requirement, a core slot or unsupported.
# Clauses with only a WEAK cue (a number, "cần", a clock time) may also be listed in `ignored` when they are a
# comment rather than a request ("Mức ăn 100k hơi thấp").
STRONG = re.compile(r'(phải|bắt buộc|nhất định|ít nhất|tối thiểu|tối đa|không quá|dưới|đúng|chỉ|đừng|không muốn|'
                    r'không được|cấm|tránh|trở lên|về trước)', re.I)
WEAK = re.compile(r'(\d+\s*(k|nghìn|ngàn|triệu|tr)\b|\d\s*sao|\bcần\b|(trước|sau|từ)\s*\d{1,2}\s*(h|giờ|:))', re.I)
MANDATORY = re.compile(f'{STRONG.pattern}|{WEAK.pattern}', re.I)
IGNORED_REASONS = ('comment', 'context', 'greeting', 'question', 'duplicate', 'instruction')
# 'instruction' = a note to the assistant about how to handle the request ("đừng bỏ yêu cầu nào", "giữ nguyên cả
# hai yêu cầu"); it may contain a strong cue. Ignored entries are shown in the answer, so nothing is dropped silently.
# meal words in a source_text that a meal requirement must carry in scope.meals ("tối thiểu/tối đa" are not meals)
MEAL_WORDS = {'breakfast': re.compile(r'\b(bữa sáng|ăn sáng|buổi sáng|sáng)\b', re.I),
              'lunch': re.compile(r'\b(bữa trưa|ăn trưa|buổi trưa|trưa)\b', re.I),
              'dinner': re.compile(r'\b(bữa tối|ăn tối|buổi tối|tối)\b(?!\s*(thiểu|đa))', re.I)}
DAY_WORD = re.compile(r'(?<!\d\s)\bngày\s*(thứ\s*)?(\d{1,2})\b(?!\s*(đêm|điểm|bữa|lần|người|giờ|tiếng|km|quán|nơi|chỗ))',
                      re.I)
SCOPE_HINT = 'scope_hint'
VI_WEEKDAY = {'thứ hai': 'monday', 'thứ 2': 'monday', 't2': 'monday', 'thứ ba': 'tuesday', 'thứ 3': 'tuesday',
              't3': 'tuesday', 'thứ tư': 'wednesday', 'thứ 4': 'wednesday', 't4': 'wednesday',
              'thứ năm': 'thursday', 'thứ 5': 'thursday', 't5': 'thursday', 'thứ sáu': 'friday',
              'thứ 6': 'friday', 't6': 'friday', 'thứ bảy': 'saturday', 'thứ 7': 'saturday', 't7': 'saturday',
              'chủ nhật': 'sunday', 'cn': 'sunday', 'cuối tuần': 'saturday'}


def empty_spec():
    return {'core': {'city': None, 'days': None, 'start_weekday': None, 'start_date': None,
                     'party': {'adults': None, 'children': [], 'seniors': 0, 'students': 0},
                     'arrival_time': None, 'departure_time': None, 'day_start': None, 'day_end': None,
                     'pace': 'normal'},
            'requirements': [], 'unsupported': [], 'ambiguities': [], 'ignored': [], 'missing': []}


def travelers(core):
    party = core.get('party') or {}
    return (party.get('adults') or 0) + len(party.get('children') or []) + (party.get('seniors') or 0) + \
        (party.get('students') or 0)


def party_people(core):
    """List of people dicts consumed by ticket selection."""
    party = core.get('party') or {}
    people = [{'kind': 'adult'} for _ in range(party.get('adults') or 0)]
    people += [{'kind': 'senior', 'age': 65} for _ in range(party.get('seniors') or 0)]
    people += [{'kind': 'student', 'residency': 'vn'} for _ in range(party.get('students') or 0)]
    for child in party.get('children') or []:
        people.append({'kind': 'child', 'age': child.get('age'), 'height_cm': child.get('height_cm')})
    return people


# ----------------------------------------------------------------------------------------------- validation

FILTER_KEYS = {'tags', 'dishes', 'names', 'zones', 'new_tags', 'match', 'area'}
SCOPE_KEYS = {'days', 'meals', 'per_day'}
FILTER_KEY_HINT = {'meals': 'meal names go in params.scope.meals, not in filter',
                   'meal': 'meal names go in params.scope.meals, not in filter',
                   'groups': 'dish groups such as "món nước" go in filter.dishes',
                   'dish_groups': 'dish groups such as "món nước" go in filter.dishes',
                   'days': 'days go in params.scope.days, not in filter'}
CUSTOM_HINT = ('supported DSL functions: count, exists, all, sum, min, max, filter, day, label, name, price, '
               'rating, star, meal, start, end, duration, travel_to, day_of, weekday, leave_time, return_time, '
               'travel_minutes, cost, dist_km, place. There is no any(); use exists(T, cond)')


def align_quote(text, message, threshold=0.88):
    """Return text unchanged when it is a substring of message; otherwise the message span it nearly copies
    (lost accents, a dropped word, other punctuation), or None. Spans are cut at word boundaries of the message."""
    import difflib
    if not isinstance(text, str) or not text.strip():
        return None
    if norm(text) in norm(message):
        return text
    words = message.split()
    want = fold(text)
    n = len(want.split())
    if not n or not words:
        return None
    best, span = 0.0, None
    for size in range(max(1, n - 2), n + 3):
        for i in range(0, len(words) - size + 1):
            cand = ' '.join(words[i:i + size])
            ratio = difflib.SequenceMatcher(None, want, fold(cand)).ratio()
            if ratio > best:
                best, span = ratio, cand
    return span.strip(' ,;') if best >= threshold else None


def align_source_texts(spec, message):
    """Repair near-copies of the message in source_text fields before validation (an LLM often drops an accent
    or a word). Text that matches nothing closely is left for the validator to report."""
    for key in ('requirements', 'unsupported', 'ignored'):
        for x in spec.get(key) or []:
            if isinstance(x, dict) and isinstance(x.get('source_text'), str):
                fixed = align_quote(x['source_text'], message)
                if fixed:
                    x['source_text'] = fixed
    quotes = spec.get('core_source_texts')
    if isinstance(quotes, list):
        spec['core_source_texts'] = [align_quote(q, message) or q for q in quotes]
    return spec


def _str_list(value, errors, where):
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        errors.append(f'{where} must be a list of strings')
        return []
    return value


def _check_filter(f, errors, where, store, target, source):
    where = f'{where}.params.filter'
    if f is None:
        return
    if not isinstance(f, dict):
        errors.append(f'{where}: filter must be an object')
        return
    for key in set(f) - FILTER_KEYS:
        errors.append(f'{where}: unknown filter key "{key}"; allowed {sorted(FILTER_KEYS)}. '
                      + FILTER_KEY_HINT.get(key, ''))
    if f.get('match', 'any') not in ('any', 'all'):
        errors.append(f'{where}.match must be any or all, source_text={source!r}.')
    area = f.get('area')
    if area is not None and (not isinstance(area, dict) or set(area) != {'level', 'name'}
                             or area['level'] not in ('district', 'ward')
                             or not isinstance(area['name'], str) or not area['name'].strip()):
        errors.append(f'{where}.area must be {{"level": "district"|"ward", "name": "area name as written"}}.')
    allowed_tags = labels.tag_keys(store, target)
    allowed_dishes = store.dish_tags | set(store.dish_groups) if target == 'meal' else set()
    tags = _str_list(f.get('tags'), errors, f'{where}.tags')
    dishes = _str_list(f.get('dishes'), errors, f'{where}.dishes')
    if target == 'meal':
        for key in list(tags):
            if key in store.food_aliases:
                tags.remove(key)
                canonical = store.food_aliases[key]
                if canonical not in dishes:
                    dishes.append(canonical)
                f['dishes'] = dishes
        for i, key in enumerate(dishes):
            dishes[i] = store.food_aliases.get(key, key)
    # Accept an ASCII spelling only when it identifies one curated dish or group.
    for index, dish in enumerate(dishes):
        if dish not in allowed_dishes and dish.isascii():
            matches = [key for key in allowed_dishes if fold(key) == fold(dish)]
            if len(matches) == 1:
                dishes[index] = matches[0]
    invalid_tags = sorted(set(tags) - allowed_tags)
    invalid_dishes = sorted(set(dishes) - allowed_dishes)
    if invalid_tags or invalid_dishes:
        invalid = ', '.join(f'{where}.{field}: {values}' for field, values in
                            (('tags', invalid_tags), ('dishes', invalid_dishes)) if values)
        errors.append(f'{invalid} invalid for target={target!r}, source_text={source!r}. '
                      'Use exact keys from the supplied target list. For meals, copy Vietnamese dish names '
                      'into filter.dishes. Use new_tags only if no existing option expresses the request.')
    _str_list(f.get('names'), errors, f'{where}: filter.names')
    _str_list(f.get('zones'), errors, f'{where}: filter.zones')
    new_tags = f.get('new_tags') or []
    if not isinstance(new_tags, list):
        errors.append(f'{where}: new_tags must be a list')
        new_tags = []
    for nt in new_tags:
        if (not isinstance(nt, dict) or not re.fullmatch(r'[a-z][a-z0-9_]{0,79}', str(nt.get('key', '')))
                or not isinstance(nt.get('name_vi'), str) or not nt['name_vi'].strip() or '_' in nt['name_vi']
                or len(nt['name_vi'].strip()) > 100
                or not isinstance(nt.get('definition'), str) or not nt['definition'].strip()):
            errors.append(f'{where}: new_tags need a snake_case key, a readable Vietnamese name_vi and a definition')
        elif nt['key'] not in allowed_tags and (nt['key'] in store.all_sight_tags()
                                                or nt['key'] in store.hotel_tags):
            errors.append(f'{where}.new_tags: key {nt["key"]!r} belongs to another target. '
                          f'Use a unique key for target={target!r}, source_text={source!r}.')


def _check_scope(s, errors, where, days):
    if s is None:
        return
    if not isinstance(s, dict):
        errors.append(f'{where}: scope must be an object')
        return
    for key in set(s) - SCOPE_KEYS:
        errors.append(f'{where}: unknown scope key "{key}"; allowed {sorted(SCOPE_KEYS)}')
    if not isinstance(s.get('days') or [], list) or not isinstance(s.get('meals') or [], list):
        errors.append(f'{where}: scope.days and scope.meals must be lists or null')
        return
    for d in s.get('days') or []:
        if not isinstance(d, int) or (days and not 1 <= d <= days):
            errors.append(f'{where}: day {d} out of range 1..{days}')
    for m in s.get('meals') or []:
        if m not in MEAL_KINDS:
            errors.append(f'{where}: unknown meal {m}')


AT_LEAST_STAR = re.compile(r'(trở lên|ít nhất|tối thiểu|trên|hơn|\bup\b|\+)', re.I)


def normalize(spec):
    """Project rules applied after parsing: every user requirement is hard; 'N sao' means exactly N."""
    reqs = spec.get('requirements')
    for r in reqs if isinstance(reqs, list) else []:
        if not isinstance(r, dict) or not isinstance(r.get('params', {}), dict):
            continue
        if r.get('template') == 'prefer':
            p = r.setdefault('params', {})
            r['template'] = 'count'
            p.update(op='>=', k=1)
            p.setdefault('scope', None)
        if r.get('template') != 'optimize':
            r['kind'] = 'hard'
        if r.get('template') == 'hotel_star':
            p = r.setdefault('params', {})
            if p.get('min') and not AT_LEAST_STAR.search(r.get('source_text') or ''):
                p['max'] = p['min']
        if r.get('template') == 'visit':
            # "khu khô Đầm Sen" names one ticket zone: the other zone is not wanted (same rule as the prompt's
            # "Đầm Sen khô" example). Naming both zones keeps both.
            p = r.setdefault('params', {})
            zones = [z for z in p.get('zones') or [] if z in TICKET_ZONES]
            if len(zones) == 1 and not p.get('forbid_zones'):
                p['forbid_zones'] = sorted(TICKET_ZONES - set(zones))
    return spec


def builtin_equivalents(store):
    """Folded phrase -> (target, field, key) for built-in dish groups, dish tags and hotel tags."""
    out = {}

    def add(phrase, value):
        f = fold(phrase)
        if f:
            out.setdefault(f, value)
    # Sight tags are left out: their synonyms are broad ("ven sông"), so a narrower new sight tag that shares a
    # word would lose its meaning. Dish and lodging labels name one concrete thing.
    for group in store.dish_groups:
        add(group, ('meal', 'dishes', group))
    for dish in store.dish_tags:
        add(dish, ('meal', 'dishes', dish))
    for key, info in store.food_definitions.items():
        if key in store.dish_tags or key in store.dish_groups:
            for phrase in [*info['vi'], *info.get('former_keys', [])]:
                add(phrase, ('meal', 'dishes', key))
    for tag, info in store.hotel_tags.items():
        add(tag.replace('_', ' '), ('hotel', 'tags', tag))
        for vi in info.get('vi', []):
            add(vi, ('hotel', 'tags', tag))
    return out


def fold_builtin_new_tags(spec, store):
    """A new tag whose key or wording is exactly a built-in dish or lodging label of the same target is that label
    (a new tag 'mon_hoa' for target meal is the dish group 'món hoa'). Using the built-in keeps the curated labels
    instead of a fresh runtime labelling of the whole pool."""
    table = builtin_equivalents(store)
    for r in spec.get('requirements') or []:
        if not isinstance(r, dict) or not isinstance(r.get('params'), dict):
            continue
        p = r['params']
        flt = p.get('filter')
        if not isinstance(flt, dict) or not isinstance(flt.get('new_tags'), list):
            continue
        target = p.get('target', 'sight')
        keep = []
        for nt in flt['new_tags']:
            if not isinstance(nt, dict):
                keep.append(nt)
                continue
            phrases = [str(nt.get('key', '')).replace('_', ' '), nt.get('name_vi') or '']
            phrases.extend(v for v in nt.get('vi') or [] if isinstance(v, str))
            hit = next((table[fold(x)] for x in phrases if table.get(fold(x), (None,))[0] == target), None)
            if hit is None:
                keep.append(nt)
                continue
            values = flt.setdefault(hit[1], [])
            if isinstance(values, list) and hit[2] not in values:
                values.append(hit[2])
        flt['new_tags'] = keep


TIME_ONLY_FUNCS = {'all', 'filter', 'day', 'day_of', 'start', 'end', 'return_time', 'leave_time'}


def time_only_custom(expr):
    """True when a custom expression only bounds clock times by constants: day_window or timing say that, and the
    solver enforces them directly instead of checking the finished plan."""
    funcs = set(re.findall(r'([a-z_]+)\s*\(', expr or ''))
    return bool(funcs) and funcs <= TIME_ONLY_FUNCS and bool(re.search(r"'\d{1,2}:\d{2}'", expr or ''))


def _empty_filter(f):
    f = f if isinstance(f, dict) else {}
    return not any(f.get(k) for k in FILTER_KEYS - {'match'})


def validate(spec, message, store, *, previous=None, new_message=None):
    """message: text the source_texts may quote (in an edit turn: new message + kept source texts).
    previous/new_message: set in an edit turn; anti-drop then checks only the new message, and every earlier
    requirement must be kept (same id) or listed in spec.removed with a reason quoted from the new message."""
    normalize(spec)
    fold_builtin_new_tags(spec, store)
    errors = []
    core = spec.get('core') or {}
    days = core.get('days')
    if days is not None and (not isinstance(days, int) or not 1 <= days <= 10):
        errors.append('core.days must be an integer 1..10 or null')
    if core.get('start_weekday') not in (None, *config.WEEKDAYS):
        errors.append('core.start_weekday must be monday..sunday or null')
    for key in ('arrival_time', 'departure_time', 'day_start', 'day_end'):
        if core.get(key) is not None and not CLOCK.match(str(core[key])):
            errors.append(f'core.{key} must be HH:MM')
    errors += core_time_evidence(spec, message, previous)
    if core.get('pace') not in ('relaxed', 'normal', 'packed'):
        errors.append('core.pace must be relaxed|normal|packed')
    msg = norm(message)
    seen = set()
    for key in ('requirements', 'unsupported', 'ambiguities', 'core_source_texts', 'removed', 'ignored'):
        value = spec.get(key)
        if value is not None and not isinstance(value, list):
            errors.append(f'{key} must be a list')
            spec[key] = []
    for i, x in enumerate(spec.get('ignored') or []):
        src = x.get('source_text') if isinstance(x, dict) else None
        if not isinstance(src, str) or not src.strip() or norm(src) not in msg:
            errors.append(f'ignored[{i}].source_text must be copied exactly from the message')
        elif x.get('reason') not in IGNORED_REASONS:
            errors.append(f'ignored[{i}].reason must be one of {list(IGNORED_REASONS)}')
        elif STRONG.search(norm(src)) and x.get('reason') != 'instruction':
            errors.append(f'ignored[{i}]: "{src}" states a requirement ({STRONG.search(norm(src)).group(0)!r}); '
                          f'write it as a requirement, a core slot or an unsupported entry, or use reason '
                          f'"instruction" only if it tells the assistant how to handle the request and asks '
                          f'nothing of the itinerary')
    party = core.get('party')
    if not isinstance(party, dict) or not isinstance(party.get('children') or [], list) or \
            not all(isinstance(c, dict) for c in party.get('children') or []):
        errors.append('core.party must be an object and party.children a list of {"age", "height_cm"} objects')
    for i, r in enumerate(list(spec.get('requirements') or [])):
        where = f'requirements[{i}]'
        if not isinstance(r, dict) or not isinstance(r.get('params', {}), dict):
            errors.append(f'{where}: each requirement must be an object with an object "params"')
            continue
        if r.get('id') in seen:
            errors.append(f'{where}: duplicate id')
        seen.add(r.get('id'))
        t = r.get('template')
        if t not in TEMPLATES:
            errors.append(f'{where}: unknown template {t}')
            continue
        if r.get('kind') not in ('hard', 'soft'):
            errors.append(f'{where}: kind must be hard|soft')
        if t in HARD_ONLY and r.get('kind') == 'soft':
            r['kind'] = 'hard'
        if t == 'optimize':
            r['kind'] = 'soft'
        src = r.get('source_text') or ''
        if not src or norm(src) not in msg:
            errors.append(f'{where}: source_text must be copied exactly from the message')
        p = r.get('params') or {}
        target = p.get('target', 'sight')
        allowed_targets = TEMPLATES[t]['params'].get('target')
        if allowed_targets and target not in allowed_targets:
            errors.append(f'{where}.params.target: {target!r} invalid for {t}. '
                          f'Valid targets: {list(allowed_targets)}. source_text={src!r}.')
        elif target in ('sight', 'meal', 'hotel'):
            _check_filter(p.get('filter'), errors, where, store, target, src)
        flt = p.get('filter')
        if isinstance(flt, dict) and flt.get('area') is not None and t not in ('count', 'only', 'avoid'):
            errors.append(f'{where}: express the geographic requirement using filter.area in count, only or avoid.')
        if t == 'hotel_has':
            if p.get('new_tags') or p.get('filter'):
                errors.append(f'{where}: hotel_has uses params.tags for existing amenities. '
                              f'For new amenities or mixed criteria, use count with target hotel, '
                              f'op >=, k 1 and filter.new_tags. source_text={src!r}.')
            field = f'{where}.params.tags'
            valid_tags = labels.tag_keys(store, 'hotel')
            invalid = set(_str_list(p.get('tags'), errors, field)) - valid_tags
            if invalid:
                errors.append(f'{field}: {sorted(invalid)} invalid for target=hotel, source_text={src!r}. '
                              f'Valid tags: {sorted(valid_tags)}.')
        _check_scope(p.get('scope'), errors, where, days)
        if t in ('count',) and (p.get('op') not in ('>=', '<=', '==') or not isinstance(p.get('k'), int)):
            errors.append(f'{where}: count needs op and integer k')
        for field, kind in TEMPLATES[t]['params'].items():
            if kind in ('name', 'name_or_hotel'):
                value = p.get(field)
                if not isinstance(value, str) or not value.strip():
                    errors.append(f'{where}: {t} needs a nonempty string in params.{field}')
            elif kind == 'names':
                _str_list(p.get(field), errors, f'{where}.params.{field}')
        for zone in list((p.get('filter') or {}).get('zones') or []) + list(p.get('zones') or []) + \
                list(p.get('forbid_zones') or []):
            if zone not in TICKET_ZONES:
                errors.append(f'{where}: unknown ticket zone {zone}; use {sorted(TICKET_ZONES)}')
        if isinstance(r.get('id'), str) and r['id'].startswith(CORE_REQ_PREFIX):
            errors.append(f'{where}: id {r["id"]!r} is reserved for trip times; write times in core and use ids r1, r2, ...')
        if t in ('avoid', 'only') and _empty_filter(p.get('filter')):
            errors.append(f'{where}: {t} needs a filter that names what it applies to (tags, dishes, names, zones, '
                          f'area or new_tags); an empty filter matches every place. source_text={src!r}. If no built-in '
                          f'tag has this meaning, declare filter.new_tags.')
        if t == 'custom':
            from travel_agent.planning import custom_dsl
            problem = custom_dsl.check(p.get('expr') or '', days)
            if problem:
                errors.append(f'{where}: custom expr invalid: {problem}. {CUSTOM_HINT}')
            elif time_only_custom(p.get('expr')):
                errors.append(f'{where}: custom only bounds clock times, source_text={src!r}. Use day_window '
                              f'(leave_after / return_before, with days) for leaving or getting back, or timing '
                              f'(target, scope.days, start_after / end_before) for when visits or meals happen.')
        if t in ('price_cap', 'budget', 'near') and not isinstance(p.get('amount', p.get('km')), (int, float)):
            errors.append(f'{where}: {t} needs a number')
        for key in ('start_after', 'end_before', 'leave_after', 'leave_before', 'return_before'):
            if p.get(key) is not None and not CLOCK.match(str(p[key])):
                errors.append(f'{where}: {key} must be HH:MM')
        if t == 'day_window' and not any(p.get(k) for k in ('leave_after', 'leave_before', 'return_before')):
            errors.append(f'{where}: day_window needs leave_after, leave_before or return_before')
    if previous is None:
        errors += anti_drop(spec, message)
    else:
        errors += anti_drop(spec, new_message or '', previous=previous)
        errors += edit_drops(spec, previous, new_message or '')
    errors += scope_hints(spec, days)
    return errors


TIME_WORD = re.compile(r'\d{1,2}\s*(h\b|h\d|giờ|g\b|:\d{2})|\b(sáng|trưa|chiều|tối|đêm)\b', re.I)
CORE_TIMES = {'arrival_time': 'giờ tới thành phố ngày đầu', 'departure_time': 'giờ rời thành phố ngày cuối',
              'day_start': 'giờ bắt đầu mỗi ngày', 'day_end': 'giờ kết thúc mỗi ngày'}


def remove_duplicate_day_bounds(spec, previous=None):
    """Keep an explicit hard window when it repeats the same daily core bound."""
    core = spec['core']
    days = core.get('days')
    if type(days) is not int or days < 1:
        return
    previous_core = (previous or {}).get('core') or {}
    quotes = [norm(q) for q in spec.get('core_source_texts') or [] if isinstance(q, str)]
    for req in spec.get('requirements') or []:
        if not isinstance(req, dict) or req.get('template') != 'day_window' or req.get('kind') != 'hard':
            continue
        params = req.get('params')
        source = norm(str(req.get('source_text') or ''))
        if not isinstance(params, dict) or not source or not any(source in q or q in source for q in quotes if q):
            continue
        scope = params.get('days')
        if scope and (not isinstance(scope, list) or not all(type(day) is int for day in scope)
                      or set(scope) != set(range(1, days + 1))):
            continue
        for slot, bound in (('day_start', 'leave_after'), ('day_end', 'return_before')):
            value = core.get(slot)
            if not isinstance(value, str) or not CLOCK.fullmatch(value) or value != params.get(bound):
                continue
            widens = (_minutes(value) < config.DEFAULT_DAY_START if slot == 'day_start'
                      else _minutes(value) > config.DEFAULT_DAY_END)
            if not widens and value != previous_core.get(slot):
                core[slot] = None


def core_time_evidence(spec, message, previous=None):
    """A core time slot is a hard bound on the trip, like a requirement, but it has no id: it must be backed by a
    quote in core_source_texts that mentions a time, and it must not repeat a day_window requirement (one clause,
    one representation). Slots unchanged from the previous turn were checked then."""
    core = spec.get('core') or {}
    prev_core = (previous or {}).get('core') or {}
    msg = norm(message)
    quotes = [norm(q) for q in spec.get('core_source_texts') or [] if isinstance(q, str)]
    timed = [q for q in quotes if q and q in msg and TIME_WORD.search(q)]
    windows = [r for r in spec.get('requirements') or [] if isinstance(r, dict) and r.get('template') == 'day_window']
    errors = []
    for key, meaning in CORE_TIMES.items():
        value = core.get(key)
        if value is None or value == prev_core.get(key):
            continue
        if not timed:
            errors.append(f'core.{key} = {value!r} ({meaning}) has no quote in core_source_texts that states this '
                          f'time. Set it only when the message says so, and copy that clause into core_source_texts')
            continue
        bounds = {'day_start': ('leave_after', 'leave_before'), 'day_end': ('return_before',),
                  'arrival_time': ('leave_after',), 'departure_time': ('return_before',)}
        same = [r['id'] for r in windows
                if isinstance(r.get('params'), dict)
                and any(r['params'].get(field) == value for field in bounds[key])
                and norm(r.get('source_text'))
                and any(norm(r.get('source_text')) in q or q in norm(r.get('source_text')) for q in timed)]
        if same:
            errors.append(f'core.{key} and day_window {same} come from the same clause; keep one representation '
                          f'(a time limit of the itinerary is day_window, {meaning} is core.{key})')
    return errors


CORE_REQ_PREFIX = 'core.'


def core_time_requirements(spec):
    """Planning copy of the spec where every core time that LIMITS the trip is a day_window requirement with id
    'core.<slot>', so the solver can relax it and name it in a conflict like any other requirement:
      arrival_time   -> day 1, leave_after          departure_time -> last day, return_before
      day_start later than the default start -> every day, leave_after
      day_end earlier than the default end   -> every day, return_before
    A day_start earlier / day_end later than the default widens the day; it stays in core (nothing to relax).
    The parsed spec (session, edit turns) keeps the core slots; only the planning copy is converted."""
    import copy
    out = copy.deepcopy(spec)
    core = out['core']
    n = core.get('days') or 1
    quotes = [q for q in out.get('core_source_texts') or [] if isinstance(q, str)]

    def quote_for(value):
        hour = str(int(value.split(':')[0]))
        timed = [q for q in quotes if TIME_WORD.search(norm(q))]
        return next((q for q in timed if re.search(rf'(?<!\d){hour}(?!\d)', q)), timed[0] if timed else None)

    rules = (('arrival_time', [1], 'leave_after', lambda v: True),
             ('departure_time', [n], 'return_before', lambda v: True),
             ('day_start', None, 'leave_after', lambda v: CLOCK.match(v) and _minutes(v) > config.DEFAULT_DAY_START),
             ('day_end', None, 'return_before', lambda v: CLOCK.match(v) and _minutes(v) < config.DEFAULT_DAY_END))
    for slot, days, bound, limits in rules:
        value = core.get(slot)
        if not value or not CLOCK.match(str(value)) or not limits(str(value)):
            continue
        out['requirements'].append({
            'id': CORE_REQ_PREFIX + slot, 'kind': 'hard', 'priority': 3, 'template': 'day_window', 'origin': 'core',
            'params': {'days': days, bound: value},
            'source_text': quote_for(value) or f'{CORE_TIMES[slot]} {value}'})
        core[slot] = None
    return out


def _minutes(clock):
    h, m = str(clock).split(':')
    return int(h) * 60 + int(m)


MEAL_SCOPED = ('count', 'only', 'avoid', 'price_cap', 'timing')
DAY_SCOPED = ('count', 'only', 'avoid', 'price_cap', 'timing', 'near')


def scope_hints(spec, days):
    """A source_text that names a meal or a day must be scoped to it ("Trưa nhất định phải có bánh mì" without
    scope.meals [lunch] silently widens the requirement to every meal). Returned with the SCOPE_HINT prefix:
    the parser asks for a repair, but accepts the spec on the last attempt if only these hints remain."""
    errors = []
    for i, r in enumerate(spec.get('requirements') or []):
        if not isinstance(r, dict) or not isinstance(r.get('params'), dict):
            continue
        t, p, src = r.get('template'), r['params'], norm(r.get('source_text'))
        scope = p.get('scope') if isinstance(p.get('scope'), dict) else {}
        where = f'{SCOPE_HINT}: requirements[{i}] ({r.get("id")})'
        if t in MEAL_SCOPED and p.get('target') == 'meal' and not scope.get('meals'):
            named = [meal for meal, rx in MEAL_WORDS.items() if rx.search(src)]
            if named:
                errors.append(f'{where}: source_text {r.get("source_text")!r} names {named}; set params.scope.meals '
                              f'to {named}, or keep it null only if the text really applies to every meal')
        day_numbers = sorted({int(m.group(2)) for m in DAY_WORD.finditer(src)})
        day_numbers = [d for d in day_numbers if not days or d <= days]
        if not day_numbers:
            continue
        if t in DAY_SCOPED and not scope.get('days'):
            errors.append(f'{where}: source_text {r.get("source_text")!r} names day {day_numbers}; set '
                          f'params.scope.days to {day_numbers}')
        elif t == 'visit' and not p.get('day') and len(day_numbers) == 1:
            errors.append(f'{where}: source_text {r.get("source_text")!r} names day {day_numbers[0]}; set params.day')
        elif t in ('day_window', 'meal_slot') and not p.get('days'):
            errors.append(f'{where}: source_text {r.get("source_text")!r} names day {day_numbers}; set params.days')
    return errors


def edit_drops(spec, previous, new_message):
    """In an edit turn an earlier requirement may disappear only when the new message replaces or removes it."""
    kept = {r.get('id') for r in spec.get('requirements') or [] if isinstance(r, dict)}
    removed = {}
    for x in spec.get('removed') or []:
        if isinstance(x, dict) and x.get('id'):
            removed[x['id']] = norm(x.get('because') or '')
    msg = norm(new_message)
    errors = []
    for r in previous.get('requirements') or []:
        rid = r.get('id')
        if rid in kept:
            continue
        because = removed.get(rid)
        if because is None:
            errors.append(f'dropped_requirement: earlier requirement {rid} ("{r.get("source_text")}") is missing. '
                          f'Keep it unchanged with the same id, or list it in "removed" with "because" quoted '
                          f'from the new message if the new message replaces or removes it')
        elif not because or because not in msg:
            errors.append(f'removed[{rid}].because must be copied exactly from the new message')
    return errors


def anti_drop(spec, message, *, previous=None):
    """Every mandatory-looking clause of the message must be covered by a requirement, core slot or unsupported."""
    covered = [norm(r.get('source_text')) for r in spec.get('requirements') or [] if isinstance(r, dict)]
    covered += [norm(u.get('source_text')) for u in spec.get('unsupported') or [] if isinstance(u, dict)]
    covered += [norm(x) for x in spec.get('core_source_texts') or [] if isinstance(x, str)]
    if previous:
        # Only a removal of an actual previous requirement can account for a clause.
        old = {r['id'] for r in previous.get('requirements', []) if r.get('id')}
        kept = {r.get('id') for r in spec.get('requirements', []) if isinstance(r, dict)}
        for item in spec.get('removed') or []:
            if isinstance(item, dict) and item.get('id') in old - kept:
                quote = norm(item.get('because'))
                if quote and quote in norm(message):
                    covered.append(quote)
    if lock := spec.get('linked_sight_lock'):
        covered.append(norm(lock['source_text']))
    errors = []
    for clause in re.split(r'[.,;!?\n]+', message):
        c = norm(clause)
        if len(c) < 6 or not MANDATORY.search(c):
            continue
        if any(c in cov or cov in c for cov in covered if cov):
            continue
        strong = STRONG.search(c)
        allowed = [norm(x.get('source_text')) for x in spec.get('ignored') or [] if isinstance(x, dict)
                   and (not strong or x.get('reason') == 'instruction')]
        if any(c in ign or ign in c for ign in allowed if ign):
            continue
        hint = ('Add a requirement, core slot (list the clause in core_source_texts) or unsupported entry'
                if strong else 'Add a requirement, core slot or unsupported entry; if the clause is only a comment '
                'and asks for nothing, list it in "ignored" with reason "comment"')
        errors.append(f'dropped_requirement: clause "{clause.strip()}" is not covered. {hint}')
    return errors


def named_sight_exclusivity(spec, message):
    """Catch a bare exclusive visit that the model reduced to a visit requirement."""
    restricted = set()
    for requirement in spec['requirements']:
        params = requirement.get('params') or {}
        if requirement['template'] == 'only' and params.get('target', 'sight') == 'sight':
            restricted.update(norm(name) for name in (params.get('filter') or {}).get('names') or ())
    message = norm(message)
    errors = []
    for requirement in spec['requirements']:
        params = requirement.get('params') or {}
        name = norm(params.get('name'))
        if requirement['template'] != 'visit' or params.get('target', 'sight') != 'sight' or not name:
            continue
        literal = norm(spec.get('named_places', {}).get(params['name'], {}).get('name', params['name']))
        pattern = (rf'\b(?:chỉ (?:tham quan|ghé|ghé thăm|đi)|only visit) {re.escape(literal)}'
                   r'(?=$|[,.!?;]| và (?:chọn|ăn|dùng|tìm|lưu trú)\b| and (?:choose|eat|find|stay)\b)')
        if name not in restricted and re.search(pattern, message):
            errors.append(f'Add a hard only requirement with filter.names for "{params["name"]}" '
                          'and quote the exclusive wording. Keep the visit requirement too.')
    return errors


# ----------------------------------------------------------------------------------------------- defaults

def weekday_from_text(text, reference):
    t = norm(text)
    for key in sorted(VI_WEEKDAY, key=len, reverse=True):
        if re.search(rf'(?<!\w){re.escape(key)}(?!\w)', t):
            return VI_WEEKDAY[key]
    m = re.search(r'\b(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\b', t)
    if m and reference:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3) or reference.year)
        try:
            day = date(y, mo, d)
            if day < reference:
                day = date(y + 1, mo, d)
            return config.WEEKDAYS[day.weekday()]
        except ValueError:
            return None
    return None


def decide(spec, message, *, asked_before):
    """Return ('ask', question) or ('plan', assumptions). Ask only when the answer changes the plan a lot."""
    core = spec['core']
    has_budget = any(r['template'] == 'budget' for r in spec['requirements'])
    missing = []
    if core.get('days') is None:
        missing.append('days')
    if core['party'].get('adults') is None and not core['party'].get('children'):
        if has_budget and not asked_before:
            missing.append('party')
    if missing and not (asked_before and missing == ['party']):
        questions = {'days': 'Chuyến đi kéo dài mấy ngày?',
                     'party': 'Đoàn có mấy người (người lớn, trẻ em kèm tuổi hoặc chiều cao)? Số người ảnh hưởng tới số phòng và ngân sách.'}
        return 'ask', '\n'.join(f'- {questions[m]}' for m in missing)
    assumptions = []
    if core['party'].get('adults') is None and not core['party'].get('children'):
        core['party']['adults'] = config.DEFAULT_ADULTS
        assumptions.append(f'Bạn không nêu số người; mình lập lịch cho {config.DEFAULT_ADULTS} người lớn.')
    if core.get('start_weekday') is None:
        core['start_weekday'] = config.DEFAULT_WEEKDAY
        assumptions.append('Bạn không nêu ngày bắt đầu; mình giả định bắt đầu Thứ Bảy (giờ mở cửa và giá vé có thể khác ngày thường).')
    if not core.get('city'):
        core['city'] = 'Ho Chi Minh City'
    for amb in spec.get('ambiguities') or []:
        assumptions.append(f"{amb.get('about')}: mình hiểu là {amb.get('chosen')}.")
    return 'plan', assumptions
