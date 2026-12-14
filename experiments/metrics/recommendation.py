"""Offline catalogue and Recommendation checks against the committed export."""
import json
from copy import copy
from datetime import timedelta
from statistics import mean

from travel_agent.shared.labels import tagging as labels

from travel_agent.shared.labels.schema import room_ids
from travel_agent.paths import POI_CATALOGUE
from travel_agent.recommendation.label_search import LabelCatalogue, price_options
from travel_agent.recommendation.planner.label_planner import Search
from travel_agent.recommendation.retriever.constraints import DAYS, application_now, check_time
from travel_agent.recommendation.retriever.data_loader import read_poi_rows
from travel_agent.recommendation.retriever.geography import coordinates, distance_m, filter_geography
from travel_agent.shared.labels.tagging import ROLE_OF_TARGET


def catalogue():
    records = read_poi_rows(POI_CATALOGUE, POI_CATALOGUE.read_bytes())
    store = LabelCatalogue(records)
    definitions = POI_CATALOGUE.with_name('labels.mongo.jsonl').read_bytes().splitlines()
    store.runtime_tags = {row['_id']: row for row in map(json.loads, definitions)
                          if row['origin'] == 'runtime'}
    for line in POI_CATALOGUE.with_name('tags.mongo.jsonl').read_bytes().splitlines():
        tag = json.loads(line)
        if tag['origin'] == 'runtime':
            poi = store.pois[tag['poi_id']]
            key = tag['tag']
            poi.labels[key] = tag['relation']
            if tag.get('rooms'):
                ids = room_ids(poi.raw)
                poi.runtime_rooms[key] = {ids.index(rid): 'D' for rid in tag['rooms']}
    return store


def match_labels(catalogue, target, poi, flt, rooms):
    if target == 'hotel':
        return any(labels.matches(catalogue, target, poi, flt, room=room)
                   and not any(labels.hotel_tag_ok(catalogue, poi, tag, room) for tag in flt['exclude_tags'])
                   for room in rooms or [None])
    return labels.matches(catalogue, target, poi, flt) and not any(
        poi.labels.get(tag) == 'D' for tag in flt['exclude_tags'])


def eligible_price(poi, search, catalogue, flt, day):
    applies, price_status, _ = price_options(poi, search, catalogue, flt, day)
    return applies and price_status in ('pass', 'not_requested')


def eligibility(store, gold, now):
    """Build field verdicts for each candidate in the frozen catalogue."""
    search = Search.model_validate({k: v for k, v in gold.items()
                                    if k not in ('anchor_poi_id', 'new_tag_reference')
                                    and not (k == 'requested_count' and v is None)})
    flt = search.filter.model_dump(exclude={'new_tags'})
    refs = {key: set(ref['poi_ids']) for key, ref in gold.get('new_tag_reference', {}).items()}
    known = set(store.builtin_tags(search.target))
    known.update(key for key, info in store.runtime_tags.items()
                 if info['role'] == ROLE_OF_TARGET[search.target])
    chosen = set(flt['tags'] + flt['exclude_tags'])
    invalid = (chosen - known - refs.keys()) | (known & refs.keys())
    if invalid:
        raise ValueError(f'Unknown or redeclared gold labels: {sorted(invalid)}')
    anchor = gold.get('anchor_poi_id')
    if anchor:
        origin = coordinates(store.pois[anchor].raw)
    elif search.location:
        pool, meta = filter_geography(store.records, search.location)
        if meta.get('unresolved_area'):
            raise ValueError(meta)
        area = {row['poi']['_id'] for row in pool}
    matrix = {}
    now = application_now({'current_time': now})
    day = now.date()
    if search.time and search.time.day_of_week:
        day += timedelta(days=(DAYS.index(search.time.day_of_week) - day.weekday()) % 7)
    price_only = search.model_copy(update={'hotel_star': None, 'room_capacity_min': None})
    no_labels = {'tags': [], 'exclude_tags': [], 'match': 'all'}
    for original in store.by_role(ROLE_OF_TARGET[search.target], schedulable=False):
        poi = copy(original)
        poi.labels = {**original.labels, **{key: 'D' if poi.id in ids else 'U' for key, ids in refs.items()}}
        rooms = [room for room in poi.raw.get('costs') or [] if room.get('type') == 'room']
        checks = {'target': True}
        if flt['tags'] or flt['exclude_tags']:
            checks['labels'] = match_labels(store, search.target, poi, flt, rooms)
        if anchor:
            point = coordinates(poi.raw)
            checks['location'] = point is not None and distance_m(origin, point) <= (search.location.radius_m or 3000)
        elif search.location:
            checks['location'] = poi.id in area
        if search.time:
            checks['time'] = check_time(poi.raw, search.time, now) == 'pass'
        if search.cost:
            checks['cost'] = eligible_price(poi, price_only, store, no_labels, day)
        if search.hotel_star:
            checks['hotel_star'] = search.hotel_star.allows(poi.star[0])
        if search.room_capacity_min:
            checks['room_capacity'] = any(
                ((room.get('room') or {}).get('capacity_adults') or 0) >= search.room_capacity_min
                for room in rooms)
        if search.target == 'hotel' or 'cong_vien_nuoc' in flt['tags']:
            checks['eligible_option'] = eligible_price(poi, search, store, flt, day)
        matrix[poi.id] = checks
    return matrix


def score(matrix, gold, returned_ids):
    fields = next(iter(matrix.values())).keys()
    results = [matrix.get(pid, {}) for pid in returned_ids]
    verdicts = {key: bool(results) and all(row.get(key, False) for row in results) for key in fields}
    if gold.get('requested_count') is not None:
        verdicts['requested_count'] = len(results) == len(set(returned_ids)) == gold['requested_count']
    eligible = sum(bool(row) and all(row.values()) for row in results)
    return dict(precision=eligible / len(results) if results else 0.0,
                requirement_coverage=sum(verdicts.values()) / len(verdicts),
                fields=verdicts, passed=all(verdicts.values()))


def aggregate(rows):
    return {key: mean(row[key] for row in rows) if rows else None
            for key in ('requirement_coverage', 'precision')}
