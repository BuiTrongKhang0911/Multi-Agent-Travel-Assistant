"""Run a Recommendation search with POI labels and target-specific prices."""
from __future__ import annotations

from travel_agent.poi_identity import poi_identity

import json
import re
import sys
from datetime import timedelta
from pathlib import Path

if __package__ == 'recommendation':
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from travel_agent.planning.candidates import ZONE_OF_TAG
from travel_agent.planning.kb import poi_facts
from travel_agent.shared.labels import tagging as labels
from travel_agent.planning.kb.store import Poi, Store
from travel_agent.planning.kb.ticket_select import applicable, select_ticket, visit_prices
from travel_agent.planning.text import to_clock
from travel_agent.orchestrator.dependencies import (
    DependencyError, ordinal, reference_context, requested_meal, require_condition, scheduled_sight_at,
)

from .planner.family_selector import LocationInput, TimeFilter
from .planner.label_planner import plan_label_search, LabelSearchPlan
from .retriever.constraints import DAYS, application_now, check_time
from travel_agent.shared.administrative_boundaries.registry import registry
from travel_agent.shared.poi_resolver.batch import resolve_many
from travel_agent.shared.poi_resolver.resolver import resolved_landmark
from travel_agent.shared.poi_resolver.response import clarification
from travel_agent.shared.poi_resolver.schema import PlaceTarget
from .retriever.geography import component, coordinates, filter_geography, named_pool, normalize, validate_location_context
from .retriever.rating import DEFAULT_REVIEW_SHARE, rank_by_rating

try:
    from ..shared.presentation import details, number, text
    from ..place_lookup.resolver import PlaceLookupError, resolve_place
except ImportError:
    from shared.presentation import details, number, text
    from place_lookup.resolver import PlaceLookupError, resolve_place


SECTION_TITLES = {'meal': ('Ăn uống', 'Food and drink'), 'hotel': ('Lưu trú', 'Accommodation'),
                  'sight': ('Tham quan', 'Sightseeing')}
PRICE_UNITS = {'dish': ('món đại diện', 'representative item'), 'room': ('phòng/đêm', 'room/night'),
               'person': ('người', 'person'), 'adult_ticket': ('vé người lớn', 'adult ticket')}
VI_WORDS = {'goi y', 'quan', 'khach san', 'tham quan', 'tim', 'cho minh', 'dia diem'}
LINKED_FACTS_REQUIRED = re.compile(
    r'\b(?:neu|chi khi|mien la|voi dieu kien|truong hop|tuong tu|giong|cung loai|cung mon|'
    r'if|provided|as long as|similar|same (?:menu|dish|type|cuisine|food|amenities))\b')
SCHEDULE_FILTER = re.compile(
    r'\b(?:khung gio|gio (?:an|ghe)|mo suot|mo cua (?:suot|trong)|'
    r'loai (?:bo )?(?:quan|nha hang)|same (?:time|hours|window)|during (?:the|that)|exclude)\b')
LINKED_TIME_REQUIRED = re.compile(
    r'\b(?:khung gio (?:an (?:sang|trua|toi) )?(?:do|trong lich|da xep)|'
    r'gio (?:an (?:sang|trua|toi)|ghe) (?:do|trong lich|da xep)|'
    r'same (?:time|hours|window)|during that (?:breakfast|lunch|dinner|visit))\b')


class LabelCatalogue(Store):
    def __init__(self, records, *, label_repository=None, label_worker_factory=None, poi_repository=None):
        self.food_tags = {}
        self.poi_repository = poi_repository
        self.records = [row if 'poi' in row else {'poi': row} for row in records]
        if any(not row['poi'].get('planning_role') for row in self.records):
            raise ValueError('Recommendation requires a POI catalogue with planning_role.')
        super().__init__(
            self.records, label_worker_factory=label_worker_factory, label_repository=label_repository,
            available_sight_tags=poi_repository.sightseeing_tags() if poi_repository is not None else None,
        )

        self.food_tags.update(self.food_definitions)
        for poi in self.by_role('food', schedulable=False):
            for key, info in self.food_definitions.items():
                if poi.category in info.get('categories', ()):
                    poi.labels.setdefault(key, 'D')
            for key in poi.dish_tags:
                poi.labels.setdefault(key, 'D')
        self.records_by_id = {poi_identity(row['poi']): row for row in self.records}

    def builtin_tags(self, target):
        if target == 'meal':
            return self.food_tags
        return super().builtin_tags(target)

    def planner_tags(self):
        result = {}
        for target in labels.ROLE_OF_TARGET:
            known = {}
            for key in sorted(labels.tag_keys(self, target, include_aliases=False)):
                info = labels.tag_info(self, target, key)
                known[key] = {'name_vi': labels.display_name(key, info), 'vi': info.get('vi', [])}
                if info.get('former_keys') and target == 'meal' and key in self.food_definitions:
                    known[key]['former_keys'] = info['former_keys']
                if info.get('members'):
                    known[key]['members'] = info['members']
                if info.get('definition'):
                    known[key]['definition'] = info['definition']
            result[target] = known
        return result


class LabelCaller:
    """Adapt the pipeline's structured callers to the Planning label verifier."""

    def __init__(self, assign, check):
        self.assign = assign
        self.check = check

    async def json(self, prompt, payload, *, purpose, temperature):
        caller = self.assign if purpose.startswith('label_new_tag:') else self.check
        return await caller(prompt, payload)


async def _location(catalogue, role_records, location, context, default_radius_m, landmark_caller, trace):
    if location is None:
        if context.get('district') or context.get('ward'):
            location = LocationInput(mode='named_area', city=context.get('city'), district=context.get('district'),
                                     ward=context.get('ward'))
        elif context.get('city') or context.get('current_location'):
            location = LocationInput(mode='current_location')
    if location is None or location.mode != 'near_place':
        return filter_geography(role_records, location, context, default_radius_m)

    anchors, area = named_pool(catalogue.records, location, context)
    if area['status'] != 'resolved':
        return [], area
    name = location.landmark
    if isinstance(name, PlaceTarget):
        anchors, _ = registry().filter(anchors, district=name.district, ward=name.ward, city=name.city)
        name = name.label()
    landmark = await resolve_place(name, anchors, landmark_caller, trace)
    origin = {'current_location': {'latitude': landmark['latitude'], 'longitude': landmark['longitude']}}
    radial = LocationInput(mode='current_location', radius_m=location.radius_m)
    pool, geography = filter_geography(role_records, radial, origin, default_radius_m)
    geography.update(location=location.model_dump(), landmark_resolution=landmark,
                     anchor_poi_id=landmark['poi_id'])
    return pool, geography


def _linked_time(search, references, request):
    if search.time_ref is None:
        return None
    entry = references[search.time_ref]
    meal = requested_meal(request)
    day = ordinal(request, 'ngày')
    if (meal and entry.get('kind') != meal) or (day and entry.get('day') != day):
        raise DependencyError('Mình chưa xác định được đúng bữa và ngày bạn muốn dùng. Bạn muốn tìm cho bữa nào?')
    if any(entry.get(field) is None for field in ('weekday', 'start', 'end')):
        raise DependencyError('Mình chưa có giờ bắt đầu và kết thúc của bữa đó. Bạn muốn tìm quán mở vào khung giờ nào?')
    return TimeFilter(mode='time_range', day_of_week=entry['weekday'],
                      start_time=to_clock(entry['start']), end_time=to_clock(entry['end']))


def linked_schedule_facts(request, references, events):
    """Project the itinerary events a linked search can use for time or exclusion."""
    if not SCHEDULE_FILTER.search(normalize(request)):
        return {}
    selected_ids = {poi_identity(entry['poi']) for entry in references.values()}
    meals = {'breakfast', 'lunch', 'dinner'}
    meal = requested_meal(request)
    day = ordinal(request, 'ngày') if len(re.findall(r'\bngày\b', request, re.I)) == 1 else None
    facts = {}
    for event in events:
        poi = event['poi']
        kind = event.get('kind')
        related_meal = kind in meals and (meal is None or kind == meal)
        if day is not None and event.get('day') != day:
            continue
        if not related_meal and poi_identity(poi) not in selected_ids:
            continue
        facts[f'event_{len(facts) + 1}'] = {
            **{field: event[field] for field in ('kind', 'day', 'weekday', 'start', 'end', 'source_planning_status')
               if field in event},
            'poi': {'_id': poi_identity(poi), 'canonical_name': poi.get('canonical_name')},
        }
    return facts


def _anchor_before_meal(request, search, references):
    """Interpret an explicit 'stop just before the meal' against the verified order."""
    if not re.search(r'\b(?:điểm|nơi)\s+(?:tham quan\s+)?(?:vừa ghé\s+)?(?:ngay\s+)?trước\s+(?:bữa|khi ăn)\b',
                     request, re.I):
        return search.anchor_ref
    meal = requested_meal(request) or references.get(search.time_ref, {}).get('kind')
    day = ordinal(request, 'ngày')
    slots = [entry for key, entry in references.items() if entry.get('source_agent') == 'planning'
             and entry.get('kind') == meal and entry.get('start') is not None
             and (day is None or entry['day'] == day) and (not search.time_ref or key == search.time_ref)]
    if len(slots) == 1:
        slot = slots[0]
        visits = [key for key, entry in references.items() if entry.get('kind') == 'sight'
                  and entry.get('source_task_id') == slot['source_task_id'] and entry.get('day') == slot['day']
                  and entry.get('end') is not None and entry['end'] <= slot['start']]
        if visits:
            return max(visits, key=lambda key: references[key]['end'])
    raise DependencyError('Mình chưa xác định được điểm ghé ngay trước bữa đó. Bạn muốn tìm quanh điểm nào?')


def _scope_landmark(location, request):
    """Move an unambiguous trailing area phrase onto the named anchor only."""
    target = location.landmark
    if not isinstance(target, PlaceTarget):
        return location
    query = ' ' + normalize(request) + ' '
    name = normalize(target.name)
    if not name or query.count(' ' + name + ' ') != 1:
        return location
    before, _, after = query.partition(' ' + name + ' ')
    if not re.search(r'\b(?:gan|quanh|near|around)$', before):
        return location
    tail = re.sub(r'^(?:o|tai|in) ', '', after)
    updates = {}
    for key in ('ward', 'district', 'city'):
        outer, inner = getattr(location, key), getattr(target, key)
        value = inner or outer
        if not value:
            continue
        phrase = normalize(value) + ' '
        if not tail.startswith(phrase):
            continue
        tail = tail[len(phrase):]
        if outer and normalize(outer) == normalize(value) and query.count(' ' + phrase) == 1:
            updates[key] = value
    if not updates:
        return location
    return location.model_copy(update={**dict.fromkeys(updates), 'landmark':target.model_copy(update=updates)})


async def _search_location(request, search, catalogue, records, context, radius, landmark, trace, references,
                           *, resolve_scheduled_ordinal=False, preselected=False):
    anchor_ref = search.anchor_ref
    if references and not preselected:
        anchor_ref = _anchor_before_meal(request, search, references)
    if resolve_scheduled_ordinal and re.search(r'\b(?:gần|quanh)\s+(?:điểm|địa điểm) tham quan\b', request, re.I):
        day = ordinal(request, 'ngày')
        position = ordinal(request, r'(?:điểm|địa điểm) tham quan')
        if day and position and any(row.get('source_agent') == 'planning' for row in references.values()):
            anchor_ref = scheduled_sight_at(references, day, position)
    if anchor_ref is None:
        return await _location(catalogue, records, search.location, context, radius, landmark, trace)
    entry = references[anchor_ref]
    poi = entry['poi']
    if re.search(r'\b(?:gần|quanh|near)\b[^.!?]*\b(?:cổng|gate|entrance)\b', request, re.I) and entry.get('kind') != 'entrance':
        raise DependencyError('Mình chưa xác định được tọa độ của đúng cổng. Bạn gửi tên cổng hoặc ghim vị trí giúp mình nhé.')
    point = coordinates(poi)
    if point is None:
        raise DependencyError('Mốc được nhắc chưa có tọa độ. Bạn muốn dùng địa chỉ hoặc ghim vị trí nào để tìm quanh đó?')
    radial = LocationInput(mode='current_location', radius_m=search.location.radius_m if search.location else None)
    origin = {'current_location': {'latitude': point[0], 'longitude': point[1]}}
    pool, geography = filter_geography(records, radial, origin, radius)
    location = search.location
    if location and any((location.ward, location.district, location.city)):
        area = LocationInput(mode='named_area', ward=location.ward, district=location.district, city=location.city)
        pool, other = await _location(catalogue, pool, area, context, radius, None, trace)
        if other['status'] != 'resolved':
            return pool, other
        geography['additional_scope'] = other
    geography.update(anchor_ref=anchor_ref, anchor_poi_id=poi_identity(poi),
                     anchor_name=poi['canonical_name'])
    return pool, geography


def _mongo_area(location, context):
    district = location.district if location else context.get('district')
    ward = location.ward if location else context.get('ward')
    city = (location.city if location else None) or context.get('city')
    meta = {'status': 'resolved', 'basis': 'mongo_catalogue', 'areas': [],
            'distances_m': {}, 'limitations': []}
    if not (district or ward or city):
        return {}, meta
    if not (district or ward) and component(city, 'city') == 'ho chi minh city':
        return {'city': 'Ho Chi Minh City'}, {**meta, 'basis': 'curated_city_dataset'}
    reg = registry()
    _, resolved = reg.filter([], district=district, ward=ward, city=city)
    if resolved['status'] != 'resolved':
        return {}, resolved
    areas = resolved['areas']
    by_id = {feature['properties']['area_id']: feature['geometry'] for feature in reg.features}
    scope = {'geometry': by_id[areas[0]['area_id']]}
    if len(areas) > 1:
        scope['ward_geometry'] = by_id[areas[1]['area_id']]
    return scope, {**meta, 'basis': 'administrative_polygon', 'areas': areas}


def _mongo_scope(search, context, references, default_radius_m, landmark):
    location = search.location
    origin, radius = None, None
    if search.anchor_ref:
        entry = references[search.anchor_ref]
        origin = coordinates(entry['poi'])
        if origin is None:
            raise DependencyError('Mốc được nhắc chưa có tọa độ. Bạn muốn dùng địa chỉ hoặc ghim vị trí nào?')
        radius = location.radius_m or default_radius_m
    area, meta = _mongo_area(location, context)
    if meta['status'] != 'resolved':
        return {}, meta
    if landmark:
        origin = landmark['latitude'], landmark['longitude']
        radius = location.radius_m or default_radius_m
        meta.update(landmark_resolution=landmark, anchor_poi_id=landmark['poi_id'])
    if origin is None and ((location and location.mode == 'current_location') or
                           (location is None and context.get('current_location'))):
        origin = coordinates(context.get('current_location') or {})
        if origin is None and (not area or location.radius_m is not None):
            _, meta = filter_geography([], location, context, default_radius_m)
            return {}, meta
        if origin:
            radius = (location.radius_m if location else None) or default_radius_m
    if search.anchor_ref:
        poi = references[search.anchor_ref]['poi']
        meta.update(anchor_ref=search.anchor_ref, anchor_poi_id=poi_identity(poi),
                    anchor_name=poi.get('canonical_name'))
    if origin is not None:
        area.update(origin=origin, radius=radius)
        meta.update(basis='mongo_geospatial_radius', radius_m=radius)
    if location is not None:
        meta['location'] = location.model_dump()
    return area, meta


SEARCH_FIELDS = {name: 1 for name in (
    'canonical_name', 'planning_role', 'category', 'opening_hours', 'costs', 'labels',
    'rating', 'dining', 'star_rating', 'latitude', 'longitude', 'address', 'onsite_dining',
)}


# Explicit facility codes can establish a fact missing from an older tag assignment.
# Accessible parking or a restroom alone does not establish an accessible entrance.
SIGHT_FACILITIES = {
    'loi_vao_xe_lan': {'wheelchair_accessible_entrance'},
    'nha_ve_sinh': {'toilets', 'wheelchair_accessible_restroom'},
    'nha_ve_sinh_ho_tro_xe_lan': {'wheelchair_accessible_restroom'},
}


def _apply_facilities(poi):
    codes = poi.raw.get('facilities') or []
    for tag, evidence in SIGHT_FACILITIES.items():
        if poi.labels.get(tag) in (None, 'U', '?') and any(code in codes for code in evidence):
            poi.labels[tag] = 'D'


def _mongo_candidate_pages(catalogue, search, flt, scope):
    repo = catalogue.poi_repository
    filters = {**scope, 'role': labels.ROLE_OF_TARGET[search.target], 'projection': SEARCH_FIELDS}
    facilities = SIGHT_FACILITIES if search.target == 'sight' else {}
    if any(tag in facilities for tag in flt['tags'] + flt.get('exclude_tags', [])):
        filters['projection'] = {**SEARCH_FIELDS, 'facilities': 1}
    # A D-only ID prefilter would drop candidates before we can inspect facilities.
    runtime = [key for tag in flt['tags'] if tag not in facilities
               if (key := labels.runtime_key_for_target(catalogue, search.target, tag))
               and catalogue.runtime_tags[key].get('coverage') == 'full'
               and catalogue.runtime_tags[key].get('storage') == 'separate_assignments']
    if runtime and (flt['match'] == 'all' or len(runtime) == len(flt['tags'])):
        sets = [repo.tag_ids(key) for key in runtime]
        filters['ids'] = set.intersection(*sets) if flt['match'] == 'all' else set.union(*sets)
    if search.text_query:
        return repo.text_pages(search.text_query, **filters)
    return repo.pages(**filters)


def _sight_prices(poi, day, zones):
    """List ticket options for one adult on the search date."""
    weekday = DAYS[day.weekday()]
    date = day.isoformat()
    for _, ticket in visit_prices(poi.raw, weekday, date):
        if ticket.get('variant') == 'ngoai_canh':
            continue
        option = select_ticket({'costs': [ticket]}, [{'kind': 'adult'}], weekday=weekday, on_date=date,
                               require_covers=zones)
        if option is None or option['total_vnd'] < 0:
            continue
        selected = option['per_person'][0]
        yield {**ticket, 'amount': option['total_vnd'], 'unit': 'person' if ticket['type'] == 'estimated_spending' else 'adult_ticket', 'variant': option['variant'],
               'covers': option['covers'], 'date': date,
               'assumed_residency': selected.get('assumed_residency', False)}, ticket


def _required_ticket_zones(poi, flt):
    water_park_tag = 'cong_vien_nuoc'
    if water_park_tag not in flt['tags']:
        return set()
    if flt['match'] == 'any' and any(
        tag != water_park_tag and poi.labels.get(tag) == 'D' for tag in flt['tags']
    ):
        return set()
    return {ZONE_OF_TAG[water_park_tag]}


def price_options(poi, search, store, flt, day):
    """Return eligibility and all passing options paired with their catalogue rows."""
    if search.target == 'hotel':
        if search.hotel_star is not None and not search.hotel_star.allows(poi.star[0]):
            return False, 'not_requested', []
        minimum = search.room_capacity_min or 0
        rooms = [room for room in poi.raw.get('costs') or [] if room.get('type') == 'room'
                 and applicable(room, DAYS[day.weekday()], day.isoformat())
                 and (not minimum or ((room.get('room') or {}).get('capacity_adults') or 0) >= minimum)
                 and labels.matches(store, 'hotel', poi, flt, room=room)
                 and not any(labels.hotel_tag_ok(store, poi, tag, room) for tag in flt['exclude_tags'])]
        if not rooms:
            return False, 'not_requested', []
        evidence = [({**room, 'amount': poi_facts.cost_amount(room), 'unit': 'room'}, room) for room in rooms]
    else:
        if (not labels.matches(store, search.target, poi, flt)
                or any(poi.labels.get(tag) == 'D' for tag in flt['exclude_tags'])):
            return False, 'not_requested', []
        if search.target == 'meal':
            evidence = [({'amount': poi.dish_price, 'unit': 'dish'}, None)] if poi.dish_price is not None else []
        else:
            zones = _required_ticket_zones(poi, flt)
            evidence = list(_sight_prices(poi, day, zones))
            if zones and not evidence:
                return False, 'not_requested', []
    evidence = [pair for pair in evidence if pair[0]['amount'] is None or pair[0]['amount'] >= 0]
    evidence.sort(key=lambda pair: float('inf') if pair[0]['amount'] is None else pair[0]['amount'])
    if search.cost is None:
        return True, 'not_requested', evidence
    priced = [pair for pair in evidence if pair[0]['amount'] is not None]
    if not priced:
        return True, 'unknown', []
    eligible = [pair for pair in priced if search.cost.allows(pair[0]['amount'])]
    return True, 'pass' if eligible else 'fail', eligible


def _project_poi(poi, target, options):
    """Give the narrator only the ticket or room options that passed the search."""
    projected = {**poi.raw}
    if options:
        cheapest, _ = options[0]
        if cheapest['amount'] is not None:
            projected['matched_price'] = cheapest
    if target == 'meal':
        return projected

    cost_types, key = ({'room'}, 'eligible_rooms') if target == 'hotel' else (
        {'entrance', 'performance', 'estimated_spending'}, 'eligible_ticket_options')
    projected[key] = [price for price, _ in options]
    projected['costs'] = [source for _, source in options] + [
        cost for cost in poi.raw.get('costs') or [] if cost.get('type') not in cost_types
    ]
    return projected


def _render_price(price, vi):
    amount = number(price['amount'])
    unit = PRICE_UNITS[price['unit']][0 if vi else 1]
    label = 'Giá tham khảo' if vi else 'Reference price'
    price_text = f'{amount} VND/{unit}' if amount is not None else (
        'Chưa có giá phòng' if vi else 'Room price unavailable')
    if description := price.get('description') or price.get('variant'):
        price_text += f' — {text(description)}'
    if date := price.get('date'):
        price_text += f' ({date})'
    if price.get('assumed_residency'):
        price_text += ' (ước tính theo nhóm khách trong hồ sơ)' if vi else ' (visitor category assumed)'
    return f'- **{label}:** {price_text}'


def render_recommendation(result_groups, original_request, narratives=None):
    q = normalize(original_request)
    vi = bool(re.search(r'[À-ỹĐđ]', original_request)) or any(f' {word} ' in f' {q} ' for word in VI_WORDS)
    if not result_groups:
        return ('Danh mục hiện hỗ trợ gợi ý ăn uống, lưu trú và tham quan.' if vi
                else 'The catalogue supports food, accommodation and sightseeing suggestions.')
    lines = []
    for group_index, group in enumerate(result_groups, 1):
        title = SECTION_TITLES[group['target']][0 if vi else 1]
        lines.append(f'## {title}')
        if group['status'] == 'insufficient_results' and group.get('count_explicit'):
            found, requested = len(group['pois']), group['requested_count']
            lines.append(f'Tìm được {found}/{requested} địa điểm đáp ứng bộ lọc.' if vi
                         else f'Found {found} of {requested} places that satisfy the filters.')
        elif group['status'] == 'insufficient_results' and not group['pois']:
            lines.append('Chưa tìm thấy địa điểm đáp ứng bộ lọc.' if vi else 'No places matched the filters.')
        lines.extend(group['limitations'])
        for index, poi in enumerate(group['pois'], 1):
            lines.append(f'### {index}. {text(poi["canonical_name"])}')
            if narration := (narratives or {}).get((group_index, poi_identity(poi))):
                lines.append(narration)
            prices = poi.get('eligible_ticket_options') or poi.get('eligible_rooms') or [poi.get('matched_price')]
            lines.extend(_render_price(price, vi) for price in prices if price)
            lines.extend(details({**poi, 'costs': []}, vi))
    return '\n\n'.join(lines)


async def recommend_by_labels(request, catalogue, planner, label_caller, *, geo_context=None,
                              default_radius_m=3000, landmark_caller=None, trace=None,
                              rating_review_share=DEFAULT_REVIEW_SHARE, narrator=None, references=None,
                              schedule_facts=None, revision=None):
    context = geo_context if geo_context is not None else json.loads(request.context or '{}')
    validate_location_context(context)
    references = references or {}
    selected_refs = None
    if schedule_facts is not None:
        selected_refs = list(references)
        references = {**references, **schedule_facts}
    linked_context = reference_context(references)
    if not LINKED_FACTS_REQUIRED.search(normalize(request.request)):
        for row in linked_context.values():
            row['poi'] = {key: value for key, value in row['poi'].items()
                          if key in {'canonical_name', 'address', 'street_address'}}
    catalogue.reload_runtime()
    old = revision['old'] if revision else {}
    issue = (revision or {}).get('issue') or {}
    choice = (revision or {}).get('choice')
    if choice and old.get('search_plan'):
        plan = LabelSearchPlan.model_validate(old['search_plan'])
    else:
        if revision and issue.get('reason') in ('ambiguous','not_found'):
            revision = {**revision, 'changes':[*revision['changes'],'location']}
        plan = await plan_label_search(request, catalogue.planner_tags(), planner, linked_context=linked_context,
                                       selected_refs=selected_refs, revision=revision)
    if trace:
        trace('agent1.plan', plan.model_dump())
    if linked_context:
        require_condition(plan.dependency_condition, linked_context, trace)
    if plan.clarification:
        if linked_context:
            raise DependencyError(plan.clarification, reason='reference_unavailable')
        return {'answer': plan.clarification, 'pois': [], 'search_results': [],
                'search_plan': plan.model_dump(), 'dependency_status': 'needs_clarification'}
    if (selected_refs is not None and LINKED_TIME_REQUIRED.search(normalize(request.request))
            and any(search.time_ref is None for search in plan.searches)):
        raise DependencyError('Mình chưa xác định được khung giờ cần dùng trong lịch.',
                              reason='reference_unavailable')
    landmarks, pinned = {}, {}
    for index, group in enumerate(old.get('groups', [])):
        if choice and str(index)==issue.get('slot'):
            pinned[index] = choice['_id']
        elif group.get('anchor') and not {'location','searches'}.intersection(revision['changes']):
            pinned[index] = group['anchor']
    fixed = {}
    if pinned:
        fixed = {p['poi']['_id']:p['poi'] for p in catalogue.poi_repository.by_ids(list(pinned.values()))}
        if set(pinned.values())-fixed.keys():
            raise DependencyError('Địa điểm làm mốc đã lưu không còn trong danh mục.')
    if catalogue.poi_repository is not None:
        for index, search in enumerate(plan.searches):
            location = search.location
            if location and location.mode == 'near_place' and not search.anchor_ref:
                if index in pinned:
                    continue
                location = _scope_landmark(location, request.request)
                plan.searches[index] = search.model_copy(update={"location":location})
                target = location.landmark
                if isinstance(target, str):
                    target = PlaceTarget(name=target, district=location.district, ward=location.ward, city=location.city)
                landmarks[index] = target
    resolved = await resolve_many(catalogue.poi_repository, landmarks.values(), landmark_caller, request.request, trace)
    groups = []
    for index, search in enumerate(plan.searches):
        target = search.target
        repo = catalogue.poi_repository
        landmark = None
        if index in pinned and search.location and search.location.mode=='near_place' and not search.anchor_ref:
            poi = fixed[pinned[index]]
            if coordinates(poi) is None:
                raise DependencyError('Địa điểm đã chọn thiếu tọa độ.')
            landmark = dict(poi_id=pinned[index],name=poi['canonical_name'],
                            latitude=poi['latitude'],longitude=poi['longitude'])
        if index in landmarks:
            anchor = landmarks[index]
            choice, matches = resolved[anchor]
            try:
                landmark = resolved_landmark(anchor.label(), choice, matches, trace)
            except PlaceLookupError as error:
                vi = bool(re.search(r'[À-ỹĐđ]', request.request)) or any(
                    f' {word} ' in f' {normalize(request.request)} ' for word in VI_WORDS)
                message = error.user_message if error.status == 'missing_coordinates' else clarification(anchor, matches, vi)
                groups.append(dict(target=target, requested_count=search.requested_count,
                                   count_explicit=search.count_explicit, status='needs_clarification',
                                   geography={'status':'needs_clarification','reason':error.status,'query':anchor.label(),
                                              'choices':[{'_id':poi_identity(p),'name':p['canonical_name'],
                                                          'address':p.get('address')} for p in matches]},
                                   candidate_count=0, pois=[], limitations=[message], filter={}))
                continue
        excluded_ids = {poi_identity(references[ref]['poi']) for ref in search.exclude_refs}
        inherited_time = _linked_time(search, references, request.request if len(plan.searches) == 1 else '')
        times = [condition for condition in (search.time, inherited_time) if condition is not None]
        aliases = dict(catalogue.food_aliases) if target == 'meal' else {}
        fresh = {tag.key for tag in search.filter.new_tags}
        requested_tags = [*search.filter.tags, *search.filter.exclude_tags]
        await labels.complete_runtime_tags(catalogue, label_caller, target,
                                           (key for key in requested_tags if key not in fresh))
        for tag in search.filter.new_tags:
            aliases[tag.key] = await labels.ensure_tag(catalogue, label_caller, target, tag.model_dump())
        flt = {'tags': [aliases.get(key, key) for key in search.filter.tags],
               'exclude_tags': [aliases.get(key, key) for key in search.filter.exclude_tags],
               'match': search.filter.match}

        limits = []
        try:
            if repo is not None:
                scope, geography = _mongo_scope(search, context, references, default_radius_m, landmark)
                pages = _mongo_candidate_pages(catalogue, search, flt, scope) if geography['status'] == 'resolved' else ()
            else:
                role_pois = catalogue.by_role(labels.ROLE_OF_TARGET[target], schedulable=False)
                role_records = [catalogue.records_by_id[poi.id] for poi in role_pois if poi.id not in excluded_ids]
                pool, geography = await _search_location(request.request, search, catalogue, role_records,
                                                         context, default_radius_m, landmark_caller, trace, references,
                                                         resolve_scheduled_ordinal=selected_refs is None and len(plan.searches) == 1,
                                                         preselected=selected_refs is not None)
                pages = (pool,)
        except PlaceLookupError as error:
            pages = ()
            geography = {'status': 'needs_clarification', 'limitations': [error.user_message]}
        used_refs = {geography.get('anchor_ref'), search.time_ref, *search.exclude_refs} - {None}
        if any(references[key].get('source_planning_status') in {'relaxed', 'partial', 'asked_conflict'}
               for key in used_refs):
            vi = bool(re.search(r'[À-ỹĐđ]', request.request))
            limits.append('Mốc hoặc giờ tìm quán lấy từ lịch đề xuất.'
                          if vi else 'The search uses a place or time from the proposed itinerary.')
        now = application_now(context) if times or target in ('sight', 'hotel') else None
        day = now.date() if now else None
        weekday = next((condition.day_of_week for condition in times if condition.day_of_week), None)
        if weekday:
            day += timedelta(days=(DAYS.index(weekday) - day.weekday()) % 7)
        found, unknown, assessed, price_by_id = [], 0, 0, {}
        for page in pages:
            candidates = (LabelCatalogue(page, label_repository=catalogue.label_repository)
                          if repo is not None else catalogue)
            for record in page:
                poi = candidates.pois[poi_identity(record['poi'])]
                if poi.id in excluded_ids:
                    continue
                assessed += 1
                time_statuses = {check_time(poi.raw, condition, now) for condition in times}
                if 'fail' in time_statuses:
                    continue
                if target == 'sight':
                    _apply_facilities(poi)
                matched, price_status, options = price_options(poi, search, candidates, flt, day)
                if not matched or price_status == 'fail':
                    continue
                if 'unknown' in time_statuses or price_status == 'unknown':
                    unknown += 1
                    continue
                if repo is not None:
                    found.append({'_id': poi.id, 'rating': poi.raw.get('rating')})
                    price_by_id[poi.id] = options
                else:
                    found.append(_project_poi(poi, target, options))

        selected = [row['poi'] for row in rank_by_rating(found, search.requested_count,
                                                        review_share=rating_review_share)]
        if repo is not None:
            ids = [poi['_id'] for poi in selected]
            selected_rows = {row['poi']['_id']: row['poi'] for row in repo.by_ids(ids)}
            selected = [_project_poi(Poi(selected_rows[pid]), target, price_by_id[pid])
                        for pid in ids if pid in selected_rows]
            geography['output_count'] = assessed
        if geography['status'] != 'resolved' and geography['status'] != 'legacy_unfiltered':
            limits.extend(geography.get('limitations') or [])
        status = ('needs_clarification' if geography['status'] == 'needs_clarification' else
                  'complete' if len(selected) == search.requested_count else 'insufficient_results')
        groups.append({'target': target, 'requested_count': search.requested_count, 'count_explicit': search.count_explicit,
                       'candidate_count': len(found), 'selection_mode': 'rating', 'status': status,
                       'filter': flt, 'pois': selected, 'geography': geography,
                       'missing_price_or_hours': unknown, 'limitations': limits,
                       **({'bound_time': inherited_time.model_dump()} if inherited_time else {})})
    pois = list({poi_identity(poi): poi for group in groups for poi in group['pois']}.values())
    narratives = None
    if pois and narrator is not None:
        try:
            narratives = await narrator(request.request, groups)
        except Exception as error:
            if trace:
                trace('recommendation.narration_fallback', {'error_type': type(error).__name__})
    result = {'search_plan': plan.model_dump(), 'search_results': groups, 'pois': pois,
              'answer': render_recommendation(groups, request.request, narratives)}
    if trace:
        trace('recommendation.label_results', result)
    return result
