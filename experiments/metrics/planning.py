"""ChinaTravel aggregation and independent grading for the HCMC sandbox."""
from collections import Counter
from copy import deepcopy
from dataclasses import replace
from datetime import date
import math

from travel_agent.planning import config
from travel_agent.planning.grounding import _day_windows, ground
from travel_agent.planning.kb import travel
from travel_agent.planning.verify import requirement
from travel_agent.planning.kb.poi_facts import cost_amount
from travel_agent.planning.kb.ticket_select import select_ticket

ENV_RULES = ('trip_shape', 'poi_role', 'opening_hours', 'chronology', 'routing',
             'meal_service', 'visit_duration', 'unique_pois', 'lodging', 'costs', 'tickets')
ROLES = {'sight': 'sightseeing', **dict.fromkeys(config.MEALS, 'food')}


def integer(value):
    return type(value) is int


def numeric(value):
    return (type(value) is int and abs(value) < 10 ** 18
            or type(value) is float and math.isfinite(value))


def leg(a, b, people):
    if a is None or b is None or a.id == b.id:
        return 0, 0, 0.0
    minutes, km = travel.between(a, b)
    return minutes, travel.fare(km, people) if km else 0, km


def ticket(poi, day, g, variant):
    start = g.spec['core'].get('start_date')
    on_date = (date.fromisoformat(start) + timedelta(days=day.index - 1)).isoformat() if start else None
    raw = poi.raw
    if variant is None:
        raw = {**raw, 'costs': [cost for cost in raw.get('costs') or [] if cost.get('variant') is None]}
    chosen = select_ticket(raw, g.people, weekday=day.weekday, on_date=on_date, variant=variant)
    if chosen and chosen['variant'] == variant:
        return chosen
    return None


async def gold_context(store, gold):
    """Bind verified Mongo IDs directly, independently of model extraction."""
    spec = deepcopy(gold['gold_spec'])
    for req in spec['requirements']:
        flt = req['params'].get('filter', {})
        for tag in flt.pop('new_tags', []):
            key = tag['key']
            flt.setdefault('tags', []).append(key)
            store.runtime_tags[key] = dict(tag, role='lodging')
            for pid, rooms in gold['new_tag_reference'][key].items():
                poi = store.pois[pid]
                poi.labels[key] = 'D'
                poi.runtime_rooms[key] = {i: 'D' for i, room in enumerate(poi.rooms)
                                          if room['room']['room_id'] in rooms}
    hard = [r for r in spec['requirements'] if r['kind'] == 'hard']
    if not hard or len({r['id'] for r in hard}) != len(hard):
        raise ValueError('Gold must have distinct hard constraint IDs')
    g = await ground(spec, store, None, bound_names=gold['bound_names'], prepare_labels=False)
    base_days = _day_windows(spec['core'], hard)
    explicit_days = _day_windows(spec['core'], hard, defaults_as_bounds=False)
    # Explicit bounds govern chronology. An earlier allowed departure does not add a required meal.
    return g, [replace(day, start=bounds.start, end=bounds.end) for day, bounds in zip(base_days, explicit_days)]


def delivered(plan):
    return (isinstance(plan, dict) and isinstance(plan.get('days'), list) and bool(plan['days'])
            and all(isinstance(d, dict) and integer(d.get('day')) and integer(d.get('leave'))
                    and integer(d.get('return')) and isinstance(d.get('events'), list)
                    and all(isinstance(e, dict) and isinstance(e.get('poi_id'), str)
                            and isinstance(e.get('kind'), str) and integer(e.get('start'))
                            and integer(e.get('end')) for e in d['events']) for d in plan['days'])
            and any(d['events'] for d in plan['days']))


def inspect_plan(store, g, base_days, plan, *, compact=False):
    """Recompute facts. Compact submissions provide choices and times; native outputs also claim costs and legs."""
    failures = {key: [] for key in ENV_RULES}

    def check(rule, valid, message):
        if not valid:
            failures[rule].append(message)

    def claim(rule, raw, field, expected, label, tolerance=0):
        if compact and field not in raw:
            return
        val = raw.get(field)
        check(rule, numeric(val) and abs(val - expected) <= tolerance, f'{label}.{field}: cần {expected}')

    def cost_claim(raw, field, expected, label):
        claim('costs', raw, field, expected, label, abs(expected) * 0.01)

    result = {'hotel': None, 'days': [], 'costs': dict.fromkeys(('food', 'hotel', 'tickets', 'transport'), 0)}
    costs = result['costs']
    hotel = plan.get('hotel')
    depot = None
    nights = len(base_days) - 1
    check('lodging', (hotel is not None) == bool(nights), 'số đêm cần khách sạn')
    if hotel is not None:
        depot = store.pois.get(str(hotel.get('poi_id'))) if isinstance(hotel, dict) else None
        hotel_reference_ok = depot is not None and depot.role == 'lodging'
        check('poi_role', hotel_reference_ok, 'khách sạn sai ID hoặc vai trò')
        if hotel_reference_ok:
            room = hotel.get('room')
            if compact:
                index = hotel.get('room_index')
                room = depot.rooms[index] if integer(index) and 0 <= index < len(depot.rooms) else None
            rooms = hotel.get('rooms')
            check('lodging', room in depot.rooms, 'hạng phòng không có trong dữ liệu')
            if room in depot.rooms and integer(rooms) and rooms > 0:
                cap = room['room'].get('capacity_adults')
                check('lodging', bool(cap and cap * rooms >= g.travelers), 'thiếu sức chứa phòng')
                claim('lodging', hotel, 'nights', nights, depot.name)
                price = cost_amount(room)
                costs['hotel'] = round(price * rooms * nights)
                cost_claim(hotel, 'cost_vnd', costs['hotel'], depot.name)
                result['hotel'] = {'poi_id': depot.id, 'room': {**room, 'amount': price},
                                   'rooms': rooms, 'name': depot.name, 'star': depot.star}
            else:
                check('lodging', False, 'thiếu phòng hợp lệ hoặc số lượng phòng')
                check('costs', False, 'không xác định được tiền phòng')
        if not hotel_reference_ok or not (numeric(depot.lat) and numeric(depot.lon)):
            check('routing', False, 'thiếu tọa độ khách sạn hợp lệ')
            check('lodging', False, 'khách sạn ngoài dữ liệu hoặc thiếu tọa độ')
            check('costs', False, 'không xác định được chi phí lưu trú hoặc đi lại')
            depot = None

    expected = {d.index: d for d in base_days}
    indices = [d['day'] for d in plan['days']]
    shape_ok = indices == list(expected) and all(d['events'] for d in plan['days'])
    check('trip_shape', shape_ok, 'số ngày, thứ tự ngày hoặc danh sách hoạt động')
    seen = set()
    references_ok = True
    unknown_costs = set()
    for raw in plan['days']:
        day = expected.get(raw['day'])
        if day is None:
            continue
        label = f'ngày {day.index}'
        lo, hi = raw['leave'], raw['return']
        if 'weekday' in raw:
            check('trip_shape', raw['weekday'] == day.weekday, f'{label}: sai thứ')
        check('chronology', day.start <= lo <= hi <= day.end, f'{label}: giờ đi/về ngoài khung')
        d = {'day': day.index, 'weekday': day.weekday, 'leave': lo, 'return': hi, 'events': []}
        result['days'].append(d)
        prev, prev_end = depot, lo
        served = Counter()
        for event in raw['events']:
            pid, kind = event['poi_id'], event['kind']
            start, end = event['start'], event['end']
            name = f'{label}/{pid}'
            check('chronology', lo <= start < end <= hi and start >= prev_end, f'{name}: trùng hoặc ngoài khung')
            check('unique_pois', pid not in seen, f'{name}: lặp POI')
            seen.add(pid)
            poi = store.pois.get(pid)
            reference_ok = poi is not None and poi.role == ROLES.get(kind)
            check('poi_role', reference_ok, f'{name}: sai ID hoặc vai trò')
            if not reference_ok:
                references_ok = False
                for rule in ('opening_hours', 'routing', 'costs'):
                    check(rule, False, f'{name}: thiếu POI hợp lệ')
                if kind in config.MEALS:
                    check('meal_service', False, name)
                if kind == 'sight':
                    for rule in ('tickets', 'visit_duration'):
                        check(rule, False, name)
                continue
            name = f'{label}/{poi.name}'
            check('opening_hours', any(a <= start < end <= b for a, b in poi.intervals(day.weekday)), name)
            location_ok = numeric(poi.lat) and numeric(poi.lon)
            check('routing', location_ok, f'{name}: thiếu tọa độ')
            if not location_ok:
                unknown_costs.add('transport')
                check('costs', False, f'{name}: không xác định được chi phí đi lại')
            minutes, fare, km = leg(prev, poi if location_ok else None, g.travelers)
            access = config.ACCESS_MINUTES if kind == 'sight' else 0
            check('routing', start >= prev_end + minutes + access, f'{name}: thiếu thời gian di chuyển')
            claim('routing', event, 'travel_minutes', minutes, name)
            if not compact or 'travel_km' in event:
                claim('routing', event, 'travel_km', km, name, 0.001)
            claim('routing', event, 'arrival', prev_end + minutes, name)
            cost_claim(event, 'fare_vnd', fare, name)
            claim('chronology', event, 'duration', end - start, name)
            e = {**event, 'duration': end - start, 'travel_minutes': minutes, 'onsite_meals': []}
            d['events'].append(e)
            costs['transport'] += fare
            prev, prev_end = poi if location_ok else None, end
            if kind == 'sight':
                variant = event.get('ticket_variant')
                chosen = ticket(poi, day, g, variant) if variant is None or isinstance(variant, str) else None
                check('tickets', chosen is not None, name)
                if chosen is None:
                    unknown_costs.add('tickets')
                    check('costs', False, f'{name}: không xác định được tiền vé')
                covers = chosen['covers'] if chosen else []
                claimed_covers = event.get('ticket_covers', [])
                if not compact or 'ticket_covers' in event:
                    check('tickets', isinstance(claimed_covers, list) and sorted(map(str, claimed_covers)) == sorted(covers),
                          f'{name}: quyền vào khu không khớp')
                min_dur, max_dur = poi.duration_for(chosen['variant']) if chosen else poi.duration
                check('visit_duration', bool(min_dur and max_dur and min_dur <= end - start <= max_dur), name)
                e.update(ticket_covers=covers, cost_vnd=round(chosen['total_vnd']) if chosen else 0,
                         max_person_vnd=round(max((x.get('amount_vnd') or 0 for x in chosen['per_person']), default=0))
                         if chosen else None)
                costs['tickets'] += e['cost_vnd']
                onsite_cost = 0
                onsite = event.get('onsite_meals', [])
                if not isinstance(onsite, list):
                    check('meal_service', False, name)
                    onsite = []
                for meal in onsite:
                    valid = isinstance(meal, str) and meal in config.MEALS and meal in poi.onsite_meals
                    if valid:
                        a, b, duration = config.MEALS[meal]
                        valid = max(a, start) <= min(b, end - duration) and end - start >= duration + 30
                    check('meal_service', valid, f'{name}: bữa tại điểm không hợp lệ')
                    if valid:
                        served[meal] += 1
                        e['onsite_meals'].append(meal)
                        if poi.onsite_cost is None:
                            unknown_costs.add('food')
                            check('costs', False, f'{name}: chưa có giá ăn tại điểm')
                        onsite_cost += round((poi.onsite_cost or 0) * g.travelers)
                cost_claim(event, 'onsite_cost_vnd', onsite_cost, name)
                costs['food'] += onsite_cost
            else:
                a, b, duration = config.MEALS[kind]
                check('meal_service', poi.serves_main_meal and poi.meal_periods.get(kind)
                      and a <= start <= b and end - start >= duration, name)
                served[kind] += 1
                if poi.meal_cost is None:
                    unknown_costs.add('food')
                    check('costs', False, f'{name}: chưa có giá ăn')
                e['cost_vnd'] = round((poi.meal_cost or 0) * g.travelers)
                costs['food'] += e['cost_vnd']
            cost_claim(event, 'cost_vnd', e['cost_vnd'], name)
        back, fare, _ = leg(prev, depot, g.travelers)
        check('routing', hi >= prev_end + back, f'{label}: thiếu thời gian về khách sạn')
        claim('routing', raw, 'return_travel_minutes', back, label)
        cost_claim(raw, 'return_fare_vnd', fare, label)
        d['return_travel_minutes'] = back
        costs['transport'] += fare
        check('meal_service', all(served[m] == 1 for m in day.meals) and all(n <= 1 for n in served.values()),
              f'{label}: bữa thiếu hoặc lặp, cần {day.meals}, có {dict(served)}')
    costs['total'] = sum(costs.values())
    sums = plan.get('costs', {})
    if 'costs' in plan:
        check('costs', isinstance(sums, dict) and set(sums) == set(costs), 'thiếu mục chi phí hoặc có mục ngoài định dạng')
    sums = sums if isinstance(sums, dict) else {}
    for key, amount in costs.items():
        cost_claim(sums, key, amount, 'costs')
    if sums:
        expected_keys = set(costs)
        check('costs', set(sums) == expected_keys and all(numeric(sums[key]) for key in expected_keys)
              and abs(sums['total'] - sum(sums[key] for key in expected_keys - {'total'})) <= 1,
              'tổng khai báo lệch tổng thành phần')
    if nights and result['hotel'] is None:
        unknown_costs.add('hotel')
    return failures, result, shape_ok and references_ok, unknown_costs


def score(store, context, plan, *, compact=False):
    g, base_days = context
    is_delivered = delivered(plan)
    if is_delivered:
        failures, effective, verifiable, unknown_costs = inspect_plan(store, g, base_days, plan, compact=compact)
    else:
        failures = {key: ['không có lịch đúng định dạng'] for key in ENV_RULES}
        verifiable, effective, unknown_costs = False, None, set()

    logical = {}
    for req in g.hard():
        params = req['params']
        kind = req['template']
        category = params.get('category')
        missing_cost = (kind == 'budget' and (category in unknown_costs or category == 'total' and unknown_costs)
                        or kind == 'price_cap' and {'sight': 'tickets', 'meal': 'food', 'hotel': 'hotel'}
                        .get(params.get('target')) in unknown_costs)
        missing_hotel = effective and not effective['hotel'] and (
            kind.startswith('hotel_') or params.get('target') == 'hotel')
        if verifiable and not missing_cost and not missing_hotel:
            logical[req['id']] = requirement(store, g, effective, req)
        else:
            logical[req['id']] = {'status': 'unverified', 'source_text': req['source_text']}
        if req.get('uses_new_tag'):
            logical[req['id']]['uses_new_tag'] = True
    environment = {key: {'status': 'fail' if errors else 'pass', 'errors': errors}
                   for key, errors in failures.items()}
    env_ok = is_delivered and not any(failures.values())
    logical_ok = is_delivered and all(r['status'] == 'pass' for r in logical.values())
    return {'delivered': is_delivered, 'environment': environment, 'logical': logical,
            'environment_ok': env_ok, 'logical_ok': logical_ok, 'final_pass': env_ok and logical_ok}


def aggregate(rows):
    def ratio(a, b):
        return a / b if b else None

    n = len(rows)
    logical_total = sum(len(r['logical']) for r in rows)

    def logical_passes(row):
        return sum(item['status'] == 'pass' for item in row['logical'].values())

    return {
        'cases': n,
        'DR': ratio(sum(r['delivered'] for r in rows), n),
        'EPR-micro': ratio(sum(item['status'] == 'pass' for r in rows for item in r['environment'].values()),
                           n * len(ENV_RULES)),
        'EPR-macro': ratio(sum(r['environment_ok'] for r in rows), n),
        'LPR-micro': ratio(sum(map(logical_passes, rows)), logical_total),
        'LPR-macro': ratio(sum(r['logical_ok'] for r in rows), n),
        'C-LPR': ratio(sum(logical_passes(r) for r in rows if r['environment_ok']), logical_total),
        'FPR': ratio(sum(r['final_pass'] for r in rows), n),
    }
