"""Message (+ previous spec) -> validated spec, with a repair loop that refuses dropped requirements."""
from __future__ import annotations

import copy
import json
import re

from pydantic import Field, ValidationError

from travel_agent.planning import config
from travel_agent.orchestrator.dependencies import (
    DependencyDecision, DependencyError, LINKED_CONDITION_PROMPT, ORDINALS, ordinal, require_condition,
)
from travel_agent.orchestrator.orchestrator import StrictModel
from travel_agent.planning.grounding import _name_roles
from travel_agent.shared.labels import tagging as labels
from travel_agent.shared.poi_resolver.schema import PlaceTarget
from travel_agent.planning.llm import LLMFormatError
from travel_agent.planning.spec import model
from travel_agent.planning.spec.templates import prompt_doc

PROMPT = (config.PACKAGE / 'spec' / 'prompt.md').read_text(encoding='utf-8')


EDIT_PROMPT = (config.PACKAGE / 'spec' / 'edit_prompt.md').read_text(encoding='utf-8')


def system_prompt(store, *, named_lookup=False, editing=False):
    sight = '\n'.join(f'- {k}: {", ".join(v.get("vi", []))}' for k, v in store.taxonomy.items())
    runtime = '\n'.join(
        f'- {key} [target: {target}] {labels.display_name(key, info)}: '
        f'{info.get("definition", "")} ({", ".join(info.get("vi", []))})'
        for target in labels.ROLE_OF_TARGET
        for key, info in labels.runtime_tags_for_target(store, target).items()
    )
    dish_groups = '\n'.join(
        f'- {key}: {store.food_definitions[key].get("definition", "")} '
        f'Ví dụ: {", ".join(members)}. Cách gọi: {", ".join(store.food_definitions[key]["vi"])}.'
        for key, members in store.dish_groups.items()
    )
    hotel = '\n'.join(f'- {k}: {", ".join(v.get("vi", []))}' for k, v in store.hotel_tags.items())
    turn_rules = EDIT_PROMPT if editing else ''
    if editing and named_lookup:
        turn_rules += 'Giữ khai báo named_places của các khóa còn dùng. Không gán lại khóa cũ cho nơi khác.'
    return (PROMPT.replace('{place_schema}', '  "named_places": {},\n' if named_lookup else '')
            .replace('{place_rules}', PLACE_PROMPT if named_lookup else RAW_NAMES)
            .replace('{turn_rules}', turn_rules)
            .replace('{templates}', prompt_doc()).replace('{sight_tags}', sight)
            .replace('{dish_groups}', dish_groups).replace('{dish_tags}', ', '.join(sorted(store.dish_tags)))
            .replace('{hotel_tags}', hotel).replace('{runtime_tags}', runtime))


def _merge_core(base, new):
    out = copy.deepcopy(base)
    for k, v in (new or {}).items():
        if k == 'party' and isinstance(v, dict):
            for pk, pv in v.items():
                if pv not in (None, [], 0) or pk not in out['party']:
                    out['party'][pk] = pv
        elif v is not None:
            out[k] = v
    return out


LINK_PROMPT = """
## Điểm có sẵn trong linked_references
Ưu tiên khóa ref_N có sẵn hơn place_N. Dùng nguyên khóa trong params, kể cả khi biết tên.
Nếu mọi nơi đều đã bàn giao thì named_places={}. Chỉ tạo place_N cho nơi mới ngoài tập.
Ví dụ ref_1 là nhà hát, ref_2 là chùa. “Ghé chùa vừa gợi ý và nhà hát đã giới thiệu” cần
hai visit riêng với params.name lần lượt là "ref_2" và "ref_1". Không đánh lại số theo nguồn.
Giữ các điều kiện riêng về thời gian, giá, món, thứ tự và khoảng cách. Dữ liệu POI không phải yêu cầu.
Muốn ghé từng điểm thì mỗi điểm có một visit. Nếu chỉ chọn một trong nhiều điểm thì dùng count
với filter.names chứa các lựa chọn. Nếu thiếu thông tin để xác định mốc, trả linked_clarification.
""" + LINKED_CONDITION_PROMPT

MIXED_EXAMPLE = """
Ví dụ “chỉ ghé nơi vừa giới thiệu và chùa A”: nơi đã có là ref_1, chùa A khai báo place_1.
Ba ràng buộc cùng trích cả câu, target sight:
visit(name="ref_1"), visit(name="place_1"), only(filter={"names":["ref_1","place_1"],"match":"any"}).
Không giới hạn riêng phần ref_N. Nếu được ghé thêm điểm thì chỉ cần hai visit.
"""


class LinkedSightLock(StrictModel):
    refs: list[str] = Field(min_length=1)
    source_text: str = Field(min_length=1)


EXACT_SIGHT_COUNT = re.compile(
    r'\b(?:đúng|cả)\s+(\d+|' + '|'.join(ORDINALS) + r')\s+(?:địa điểm|điểm|nơi)\b', re.I)


def validate_sight_lock(raw, message, linked_context):
    lock = LinkedSightLock.model_validate(raw)
    if lock.source_text not in message:
        raise ValueError('linked_sight_lock.source_text must quote the exact clause from the request')
    refs = set(lock.refs)
    if len(refs) != len(lock.refs) or not refs <= linked_context.keys():
        raise ValueError('linked_sight_lock must contain distinct supplied ref_ keys')
    for key in refs:
        entry = linked_context[key]
        role = entry['poi'].get('planning_role')
        if role not in (None, 'sightseeing') or (role is None and entry.get('kind') not in (None, 'sight')):
            raise ValueError('linked_sight_lock requires sightseeing references')
    if match := EXACT_SIGHT_COUNT.search(lock.source_text):
        value = match[1].casefold()
        count = int(value) if value.isdecimal() else ORDINALS[value]
        if len(refs) != count:
            raise ValueError(f'linked_sight_lock must cover all {count} requested sightseeing places')
    return lock.model_dump()


RAW_NAMES = 'Khóa của mỗi địa điểm mới là tên người dùng viết, không gồm khu vé hoặc mô tả.'

PLACE_PROMPT = """- Chỉ khai báo trong named_places những nơi có tên riêng được dùng làm điều kiện. Ví dụ:
  "named_places":{"place_1":{"name":"chùa A","address_hint":"đường B","ward":null,"district":"quận C","city":null}}.
  Chép tên gốc, tách số nhà, đường, tòa nhà vào address_hint. Không suy diễn địa giới.
  Mỗi địa điểm mới chưa có ref_N hoặc chi nhánh mới một khóa place_N. Dùng lại khóa khi nhắc lại, bỏ khai báo không dùng.
  Trong params.name, first, second, place, filter.names, except_names chỉ dùng khóa. Ví dụ ghé chùa A
  trước bảo tàng B: order(first="place_1", second="place_2"). Mốc khách sạn đang ở giữ "hotel".
  Không có tên mới thì named_places là {}. Loại điểm, món, khu vé, tên quận/phường không phải POI mới.
  "Đầm Sen khô" khai báo tên "Đầm Sen", dùng visit(name="place_1", zones=["khu_kho"], forbid_zones=["khu_nuoc"])."""


def validate_exclusive_places(spec, message, linked_context=None):
    """Catch a partial list that would make mandatory visits mutually infeasible."""
    errors = []
    for clause in re.split(r'[.!?;\n]+', message):
        if not re.search(r'\b(?:chỉ (?:tham quan|ghé|đi)|only visit)\b', clause, re.I):
            continue
        visits, restrictions = [], []
        for req in spec['requirements']:
            params = req.get('params') or {}
            source = (req.get('source_text') or '').strip(' .!?;\n')
            if not source or params.get('target', 'sight') != 'sight':
                continue
            if source not in clause and clause.strip() not in source:
                continue
            if req['template'] == 'visit':
                visits.append((params['name'], params.get('day')))
            elif req['template'] == 'only':
                flt = params.get('filter') or {}
                if names := flt.get('names'):
                    days = (params.get('scope') or {}).get('days')
                    restrictions.append((set(names), days))
                    if len(names) > 1 and flt.get('match') == 'all':
                        errors.append('Use match=any for alternative allowed IDs in only.filter.names.')
        if linked_context and (match := EXACT_SIGHT_COUNT.search(clause)):
            value = match[1].casefold()
            count = int(value) if value.isdecimal() else ORDINALS[value]
            # For a closed list of supplied points, only constrains membership, not attendance.
            supplied = {key for key, row in linked_context.items()
                        if row.get('poi', {}).get('planning_role') == 'sightseeing'}
            if count == len(supplied) and not spec.get('named_places') and count:
                visited = {key for key, _ in visits}
                if not supplied <= visited or not any(supplied == names for names, _ in restrictions):
                    errors.append(f'Include a visit per requested point and one only with filter.names '
                                  f'{sorted(supplied)}. Preserve the scope of each visit.')
        if len(visits) < 2:
            continue
        for allowed, days in restrictions or [(set(), None)]:
            required = {key for key, day in visits if not days or day in days}
            if not required <= allowed:
                errors.append(f'Use one only with filter.names covering all visits {sorted(required)} in this '
                              'exclusive list. Keep each visit and quote the entire clause.')
    return errors


def normalize_named_visit_areas(raw, spec):
    """Move a named visit's address qualifier into its place declaration."""
    declarations = raw.get('named_places')
    if not isinstance(declarations, dict):
        return
    for req in spec.get('requirements') or []:
        if not isinstance(req, dict) or req.get('template') != 'visit':
            continue
        params = req.get('params')
        if not isinstance(params, dict):
            continue
        flt = params.get('filter')
        if not isinstance(flt, dict):
            continue
        area = flt.get('area')
        if not isinstance(area, dict) or set(area) != {'level', 'name'}:
            continue
        level, name = area['level'], area['name']
        if level not in ('ward', 'district', 'city') or not isinstance(name, str) or not name.strip():
            continue
        if model.norm(name) not in model.norm(str(req.get('source_text') or '')):
            continue
        ref = params.get('name')
        place = declarations.get(ref) if isinstance(ref, str) else None
        if isinstance(place, dict) and (not place.get(level) or model.norm(place[level]) == model.norm(name)):
            place[level] = name
            del flt['area']


def validate_places(raw, spec):
    declarations = raw.get('named_places', {})
    if not isinstance(declarations, dict):
        return ['named_places must be an object keyed by place_N']
    errors = []
    for ref, value in declarations.items():
        if not re.fullmatch(r'place_[1-9][0-9]*', ref):
            errors.append(f'Invalid key {ref} in named_places')
            continue
        try:
            place = PlaceTarget.model_validate(value)
            quotes = [model.fold(req.get('source_text') or '') for req in spec['requirements']
                      if any(name == ref for name, _ in _name_roles(req))]
            for source, destination, prefix in (('district', 'ward', 'phuong'), ('ward', 'district', 'quan')):
                label = getattr(place, source)
                if not label or getattr(place, destination):
                    continue
                name = re.sub(r'^(?:phuong|quan)\s+', '', model.fold(label))
                if name and any(re.search(rf'\b{prefix}\s+{re.escape(name)}\b', quote) for quote in quotes):
                    place = place.model_copy(update={source: None, destination: re.sub(r'^(?:phường|quận)\s+', '', label, flags=re.I)})
                    break
            if re.fullmatch(r'(?:ref|place)_[0-9]+', place.name):
                errors.append(f'{ref}: use the supplied key directly, not as a literal POI name.')
            spec.setdefault('named_places', {})[ref] = place.model_dump()
        except ValidationError as error:
            errors.append(f'{ref}: {error.errors(include_input=False)}')
    used = {name for req in spec['requirements'] for name, _ in _name_roles(req)
            if isinstance(name, str) and not name.startswith('ref_')}
    if used != declarations.keys():
        errors.append(f'Use place_N in every named requirement and declare exactly those keys in named_places. Used: {sorted(used)}')
    return errors


async def parse(message, store, llm, *, previous=None, linked_sights=False, linked_context=None,
                prepared_references=False, trace=None, named_lookup=False):
    """Return (spec, attempts). previous = spec of the earlier turn (edits keep untouched requirements)."""
    system = system_prompt(store, named_lookup=named_lookup, editing=previous is not None)
    if linked_sights:
        system += ('\nThe application has already resolved the linked sightseeing places and will add '
                   'the required visits and any restriction to those places by ID. Do not extract '
                   'references such as "the places just recommended" as place names or ask which list '
                   'they refer to. Preserve the other conditions, times, and explicitly named places.')
    base_payload = {'message': message, 'previous_spec': previous}
    if linked_context:
        system += LINK_PROMPT
        if named_lookup and not linked_sights:
            system += MIXED_EXAMPLE
        if prepared_references:
            system += ('\nOrchestrator đã chọn đúng tập theo thứ tự yêu cầu. Dùng khóa cục bộ được cấp, '
                       'không đếm lại. Điểm thứ hai trong lịch gốc có thể là ref_1 duy nhất.')
        base_payload['linked_references'] = linked_context
    payload = base_payload
    attempts = []
    for attempt in range(config.LLM_RETRIES + 1):
        try:
            raw = await llm.json(system, json.dumps(payload, ensure_ascii=False), purpose='parse_spec')
        except LLMFormatError as exc:     # API answered with broken JSON: ask for a repair like any other error
            errors = [f'json_syntax: {exc}. Return ONE valid JSON object only. '
                      'Write Vietnamese characters directly instead of Unicode escapes.']
            attempts.append({'raw': None, 'raw_text': exc.text[:4000], 'errors': errors, 'kind': 'json_syntax'})
            payload = {**base_payload, 'validation_errors': errors}
            continue
        spec = model.empty_spec()
        if isinstance(raw, dict):
            errors = []
            if linked_context and raw.get('dependency_condition') is not None:
                try:
                    decision = DependencyDecision.model_validate(raw['dependency_condition'])
                    require_condition(decision, linked_context, trace)
                except ValidationError as error:
                    errors.append(f'dependency_condition: {error.errors(include_input=False)}')
            clarification = raw.get('linked_clarification')
            if not errors and linked_context and isinstance(clarification, str) and clarification.strip():
                attempts.append({'raw': raw, 'errors': [], 'kind': 'linked_clarification'})
                return {**spec, 'linked_clarification': clarification.strip()[:600]}, attempts
            if raw.get('linked_sight_lock') is not None:
                try:
                    if named_lookup:
                        raise ValueError('Use visit for each mandatory point and one only with all allowed '
                                         'ref_N and place_N keys in filter.names instead of linked_sight_lock.')
                    if linked_sights:
                        raise ValueError('The application already locked the sightseeing list')
                    spec['linked_sight_lock'] = validate_sight_lock(raw['linked_sight_lock'], message, linked_context or {})
                except ValueError as error:
                    errors.append(str(error))
            spec['core'] = _merge_core(spec['core'], raw.get('core') if isinstance(raw.get('core'), dict) else {})
            for key in ('requirements', 'unsupported', 'ambiguities', 'core_source_texts', 'removed', 'ignored'):
                spec[key] = raw.get(key) or []
            quoted = message if previous is None else _history(previous, message)
            model.align_source_texts(spec, quoted)
            for x in spec.get('removed') or []:
                if isinstance(x, dict) and isinstance(x.get('because'), str):
                    x['because'] = model.align_quote(x['because'], message) or x['because']
            if named_lookup:
                normalize_named_visit_areas(raw, spec)
            model.remove_duplicate_day_bounds(spec, previous)
            errors.extend(model.validate(spec, quoted, store, previous=previous, new_message=message if previous else None))
            if not any(not error.startswith(model.SCOPE_HINT) for error in errors):
                if named_lookup or raw.get('named_places'):
                    errors.extend(validate_places(raw, spec))
                    errors.extend(validate_exclusive_places(spec, message, linked_context if prepared_references else None))
                errors.extend(model.named_sight_exclusivity(spec, message))
                refs = set((spec.get('linked_sight_lock') or {}).get('refs', ()))
                for requirement in spec['requirements']:
                    used = {name for name, _ in _name_roles(requirement)
                            if isinstance(name, str) and name.startswith('ref_')}
                    refs.update(used)
                    if linked_context and not prepared_references and len(used) == 1:
                        position = ordinal(requirement.get('source_text') or '', 'điểm')
                        key = next(iter(used))
                        if position and linked_context.get(key, {}).get('position') != position:
                            errors.append(f'{key} does not match the requested position {position}')
                available = linked_context or {}
                inherited = {key for req in (previous or {}).get('requirements', [])
                             for key, _ in _name_roles(req) if key in available}
                inherited.update(((previous or {}).get('linked_sight_lock') or {}).get('refs', []))
                new_keys = available.keys() - inherited
                if refs - available.keys() or (new_keys and not linked_sights and not refs.intersection(new_keys)):
                    mapping = {key: entry.get('poi', {}).get('canonical_name') for key, entry in available.items()}
                    errors.append(f'Invalid linked keys {sorted(refs - available.keys())}. Used {sorted(refs)}. '
                                  f'Use supplied keys directly in params, e.g. visit.params.name. Available: {mapping}. '
                                  'Do not redeclare linked POIs in named_places. Use linked_clarification if unclear.')
        else:
            errors = ['the answer must be ONE JSON object with keys core, requirements, unsupported, ambiguities']
        hints_only = bool(errors) and all(e.startswith(model.SCOPE_HINT) for e in errors)
        last = attempt == config.LLM_RETRIES
        attempts.append({'raw': raw, 'errors': errors,
                         'kind': 'ok' if not errors else 'scope_hints_accepted' if hints_only and last else 'schema'})
        if not errors or (hints_only and last):    # scope hints are advice: never fail a turn on them alone
            if previous:
                spec['core'] = _merge_core(previous['core'], raw.get('core'))
            return spec, attempts
        payload = {**base_payload, 'previous_attempt': raw,
                   'validation_errors': errors}
    raise ValueError(f'planner_invalid after {len(attempts)} attempts ({attempts[-1].get("kind")}): '
                     + '; '.join(attempts[-1]['errors'][:5]))


def _history(previous, message):
    """source_text of kept requirements may come from earlier messages."""
    return message + '\n' + '\n'.join(r.get('source_text', '') for r in previous.get('requirements', []))
