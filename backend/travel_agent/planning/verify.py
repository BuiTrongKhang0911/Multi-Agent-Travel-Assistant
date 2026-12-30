"""Independent check of the produced plan: every requirement (pass / fail / unverified, with evidence) and
environment rules (opening hours, meal windows, order of events, day windows, cost arithmetic).

It re-reads the knowledge base instead of trusting solver internals, so translation bugs show up here.
"""
from __future__ import annotations

from travel_agent.planning import config
from travel_agent.planning.candidates import ZONE_OF_TAG
from travel_agent.planning.kb import areas, travel
from travel_agent.shared.labels import tagging as labels
from travel_agent.planning.text import money, to_clock, to_min


def _items(plan, target, store, scope=None):
    """[(day, meal or None, poi, event)] used by the plan."""
    scope = scope or {}
    out = []
    for d in plan['days']:
        if scope.get('days') and d['day'] not in scope['days']:
            continue
        for e in d['events']:
            if target == 'sight' and e['kind'] == 'sight':
                out.append((d['day'], None, store.pois[e['poi_id']], e))
            if target == 'meal':
                if e['kind'] != 'sight' and (not scope.get('meals') or e['kind'] in scope['meals']):
                    out.append((d['day'], e['kind'], store.pois[e['poi_id']], e))
                for meal in e.get('onsite_meals') or []:
                    if not scope.get('meals') or meal in scope['meals']:
                        out.append((d['day'], meal, store.pois[e['poi_id']], {**e, 'onsite': True}))
    return out


def _match(store, g, target, poi, event, flt):
    if target == 'meal' and event.get('onsite'):
        return labels.matches_onsite(store, poi, flt)
    if not labels.matches(store, target, poi, flt, resolved=g.resolved):
        return False
    explicit = set((flt or {}).get('zones') or [])
    if explicit and target == 'sight':
        return explicit <= set(event.get('ticket_covers') or ())
    zones = {ZONE_OF_TAG[t] for t in (flt or {}).get('tags') or [] if t in ZONE_OF_TAG and poi.labels.get(t) == 'D'}
    if zones and event.get('ticket_covers') is not None and any(
            c.get('covers') for c in poi.raw.get('costs') or []):
        return zones <= set(event.get('ticket_covers') or ())
    return True


def requirement(store, g, plan, r):
    p, t = r.get('params') or {}, r['template']
    target = p.get('target', 'sight')
    res = {'id': r['id'], 'kind': r['kind'], 'template': t, 'source_text': r.get('source_text'), 'status': 'pass',
           'evidence': ''}

    def fail(msg):
        res.update(status='fail', evidence=msg)
        return res

    area = (p.get('filter') or {}).get('area')
    if area:
        boundary = areas.resolve(area['level'], area['name'])
        if boundary is None:
            res.update(status='unverified', evidence=f'Chưa xác định địa giới “{area["name"]}”.')
            return res
        res['area'] = {k: boundary['properties'][k] for k in ('area_id', 'name', 'level', 'era')}

    if t == 'count':
        scope = p.get('scope') or {}
        groups = ([{**scope, 'days': [d]} for d in (scope.get('days') or [x['day'] for x in plan['days']])]
                  if scope.get('per_day') else [scope])
        counts = []
        for sc in groups:
            if target == 'hotel':
                h = plan.get('hotel')
                n = int(bool(h) and labels.matches(store, 'hotel', store.pois[h['poi_id']], p.get('filter'),
                                                   resolved=g.resolved, room=h['room']))
            else:
                hits = [poi.name for _, _, poi, e in _items(plan, target, store, sc) if _match(store, g, target, poi, e, p.get('filter'))]
                n = len(hits)
                res.setdefault('matched', []).extend(h for h in hits if h not in res.get('matched', []))
            counts.append(n)
            ok = {'>=': n >= p['k'], '<=': n <= p['k'], '==': n == p['k']}[p['op']]
            if not ok:
                return fail(f'có {n}, cần {p["op"]} {p["k"]}')
        res['evidence'] = f'đếm được {counts if len(counts) > 1 else counts[0]}'
    elif t in ('only', 'avoid'):
        keep = {pid for n in p.get('except_names') or [] for pid in g.resolved.get(n, [])}
        bad, undecided = [], []
        for day, meal, poi, e in _items(plan, target, store, p.get('scope')):
            if t == 'avoid' and poi.id in keep:
                continue
            if ((area and areas.membership(area, poi) is None)
                    or (not e.get('onsite') and labels.unknown(store, target, poi, p.get('filter')))):
                undecided.append(poi.name)
                continue
            hit = _match(store, g, target, poi, e, p.get('filter'))
            if (t == 'only' and not hit) or (t == 'avoid' and hit and poi.id not in keep):
                bad.append(f'{poi.name} (ngày {day})')
        if target == 'hotel' and plan.get('hotel'):
            h = plan['hotel']
            poi = store.pois[h['poi_id']]
            if t == 'only' or poi.id not in keep:
                hit = labels.matches(store, 'hotel', poi, p.get('filter'), resolved=g.resolved, room=h['room'])
                if area and labels.unknown(store, 'hotel', poi, p.get('filter'), h['room']):
                    undecided.append(poi.name)
                elif (t == 'only' and not hit) or (t == 'avoid' and hit):
                    bad.append(poi.name)
        if bad:
            return fail('không đạt: ' + ', '.join(bad[:4]))
        if undecided:
            res.update(status='unverified', evidence='chưa đủ dữ liệu để xác nhận: ' + ', '.join(undecided[:4]))
            return res
        res['evidence'] = 'mọi mục trong phạm vi đều thỏa'
    elif t == 'visit':
        ids = set(g.resolved.get(p['name'], [])[:1])
        if not ids:
            res.update(status='unverified', evidence='không xác định được địa điểm')
            return res
        if target == 'hotel':
            return res if plan.get('hotel') and plan['hotel']['poi_id'] in ids else fail('không ở khách sạn này')
        found = [(day, meal, e) for day, meal, poi, e in _items(plan, target, store) if poi.id in ids]
        if p.get('day'):
            found = [x for x in found if x[0] == p['day']]
        if p.get('meal'):
            found = [x for x in found if x[1] == p['meal']]
        if not found:
            return fail('không có trong lịch' + (f' ngày {p["day"]}' if p.get('day') else ''))
        e = found[0][2]
        covers = set(e.get('ticket_covers') or ())
        if target == 'sight' and p.get('zones') and not set(p['zones']) <= covers:
            return fail(f'vé đã chọn không gồm {", ".join(p["zones"])}')
        if target == 'sight' and set(p.get('forbid_zones') or []) & covers:
            return fail(f'vé đã chọn có {", ".join(set(p["forbid_zones"]) & covers)}')
        problem = _time_problem(p, e)
        if problem:
            return fail(problem)
        res['evidence'] = f'ngày {found[0][0]}, {to_clock(e["start"])}–{to_clock(e["end"])}'
    elif t == 'timing':
        bad = [f'{poi.name}: {_time_problem(p, e)}' for _, _, poi, e in _items(plan, target, store, p.get('scope'))
               if _match(store, g, target, poi, e, p.get('filter')) and _time_problem(p, e)]
        if bad:
            return fail('; '.join(bad[:3]))
    elif t == 'price_cap':
        unit, cap, bad = p['unit'], p['amount'], []
        for _, _, poi, e in _items(plan, target, store, p.get('scope')):
            if p.get('filter') and not _match(store, g, target, poi, e, p['filter']):
                continue
            if target == 'sight':
                # per person = the most expensive ticket of one member (a child discount must not hide it)
                value = e['max_person_vnd'] if e.get('max_person_vnd') is not None else e['cost_vnd'] / max(1, g.travelers)
            elif e.get('onsite'):
                value = poi.onsite_cost
            elif unit == 'dish':
                value = poi.dish_price or poi.meal_cost
            else:
                value = poi.meal_cost
            if value is None:
                res.update(status='unverified', evidence=f'{poi.name} chưa có giá')
            elif value > cap:
                bad.append(f'{poi.name} {money(value)}')
        if target == 'hotel' and plan.get('hotel'):
            room = plan['hotel']['room']
            price = room.get('amount') or 0
            value = price if unit == 'night_room' else price * plan['hotel']['rooms']
            if value > cap:
                bad.append(f'{plan["hotel"]["name"]} {money(value)}')
        if bad:
            return fail('vượt trần: ' + ', '.join(bad[:4]))
    elif t == 'budget':
        spent = plan['costs'][p['category']]
        if spent > p['amount']:
            return fail(f'{money(spent)} > {money(p["amount"])}')
        res['evidence'] = f'{money(spent)} ≤ {money(p["amount"])}'
    elif t == 'hotel_star':
        h = plan.get('hotel')
        if not h:
            res.update(status='unverified', evidence='chuyến không cần khách sạn')
            return res
        value, status = h['star']
        if value is None:
            res.update(status='unverified', evidence='khách sạn chưa có hạng sao trong dữ liệu')
        elif (p.get('min') and value < p['min']) or (p.get('max') and value > p['max']):
            return fail(f'{value} sao')
        else:
            res['evidence'] = f'{value} sao (nguồn: {status})'
            if status == 'text_mention':
                res['confidence'] = 'low'
    elif t == 'hotel_has':
        h = plan.get('hotel')
        if not h:
            return fail('lịch chưa xếp khách sạn')
        poi = store.pois[h['poi_id']]
        tags = p.get('tags') or []
        missing = [tag for tag in tags if not labels.hotel_tag_ok(store, poi, tag, h['room'])]
        if missing:
            return fail('thiếu ' + ', '.join(missing))
        room_features, hotel_features = [], []
        for tag in tags:
            info = labels.tag_info(store, 'hotel', tag)
            name = next(iter(info.get('vi') or []), tag.replace('_', ' '))
            if info.get('scope') == 'room' or tag in poi.runtime_rooms:
                room_features.append(name)
            else:
                hotel_features.append(name)
        res['evidence'] = '; '.join(prefix + ', '.join(features) for prefix, features in (
            ('hạng phòng đã chọn có ', room_features), ('khách sạn có ', hotel_features),
        ) if features)
    elif t == 'near':
        ref = None
        if p['place'] == 'hotel' and plan.get('hotel'):
            ref = store.pois[plan['hotel']['poi_id']]
        elif g.resolved.get(p['place']):
            ref = store.pois[g.resolved[p['place']][0]]
        if ref is None:
            res.update(status='unverified', evidence='không xác định được mốc')
            return res
        items = ([(None, None, store.pois[plan['hotel']['poi_id']], {})] if target == 'hotel' and plan.get('hotel')
                 else _items(plan, target, store, p.get('scope')))
        far = [f'{poi.name} {travel.haversine_km((ref.lat, ref.lon), (poi.lat, poi.lon)):.1f} km'
               for _, _, poi, e in items if (not p.get('filter') or _match(store, g, target, poi, e, p['filter']))
               and travel.haversine_km((ref.lat, ref.lon), (poi.lat, poi.lon)) > p['km']]
        if far:
            return fail('xa hơn giới hạn: ' + ', '.join(far[:3]))
    elif t == 'day_window':
        for d in plan['days']:
            if p.get('days') and d['day'] not in p['days']:
                continue
            if p.get('leave_after') and d['leave'] < to_min(p['leave_after']):
                return fail(f'ngày {d["day"]} rời lúc {to_clock(d["leave"])}')
            if p.get('leave_before') and d['events'] and d['leave'] > to_min(p['leave_before']):
                return fail(f'ngày {d["day"]} rời lúc {to_clock(d["leave"])}, muộn hơn {p["leave_before"]}')
            if p.get('return_before') and d['return'] > to_min(p['return_before']):
                return fail(f'ngày {d["day"]} về lúc {to_clock(d["return"])}')
    elif t == 'order':
        pos = {}
        for d in plan['days']:
            for e in d['events']:
                pos[e['poi_id']] = (d['day'], e['start'])
        a = next((pos[i] for i in g.resolved.get(p['first'], []) if i in pos), None)
        b = next((pos[i] for i in g.resolved.get(p['second'], []) if i in pos), None)
        if a is None or b is None:
            return fail('một trong hai địa điểm không có trong lịch')
        if a >= b:
            return fail('điểm thứ nhất không được ghé trước điểm thứ hai')
    elif t == 'travel_limit':
        for d in plan['days']:
            legs = [e['travel_minutes'] for e in d['events']] + [d['return_travel_minutes']]
            if p.get('per_leg_minutes') and max(legs, default=0) > p['per_leg_minutes']:
                return fail(f'ngày {d["day"]} có chặng {max(legs)} phút')
            if p.get('per_day_minutes') and sum(legs) > p['per_day_minutes']:
                return fail(f'ngày {d["day"]} đi {sum(legs)} phút')
    elif t == 'meal_slot':
        for d in plan['days']:
            if p.get('days') and d['day'] not in p['days']:
                continue
            served = {e['kind'] for e in d['events']} | {m for e in d['events'] for m in e.get('onsite_meals') or []}
            if p['meal'] not in served:
                return fail(f'ngày {d["day"]} không có bữa {p["meal"]}')
    elif t == 'prefer':
        n = sum(_match(store, g, target, poi, e, p.get('filter')) for _, _, poi, e in _items(plan, target, store, p.get('scope')))
        res.update(status='pass' if n else 'fail', evidence=f'{n} mục phù hợp')
    elif t == 'optimize':
        res['evidence'] = 'đã đưa vào mục tiêu tối ưu'
    elif t == 'custom':
        from travel_agent.planning import custom_dsl
        res.update(custom_dsl.evaluate(store, g, plan, r))
    return res


def _time_problem(p, e):
    if p.get('start_after') and e['start'] < to_min(p['start_after']):
        return f'bắt đầu {to_clock(e["start"])} sớm hơn {p["start_after"]}'
    if p.get('end_before') and e['end'] > to_min(p['end_before']):
        return f'kết thúc {to_clock(e["end"])} muộn hơn {p["end_before"]}'
    if p.get('min_minutes') and e['duration'] < p['min_minutes']:
        return f'chỉ {e["duration"]} phút'
    if p.get('max_minutes') and e['duration'] > p['max_minutes']:
        return f'{e["duration"]} phút, vượt {p["max_minutes"]}'
    return None


def environment(store, g, plan):
    errors = []
    seen = set()
    for day, d in zip(g.days, plan['days']):
        clock = d['leave']
        if d['leave'] < day.start or d['return'] > day.end:
            errors.append(f'ngày {d["day"]}: ra/về ngoài khung {to_clock(day.start)}–{to_clock(day.end)}')
        for e in d['events']:
            poi = store.pois[e['poi_id']]
            if e['poi_id'] in seen:
                errors.append(f'{poi.name} xuất hiện hai lần')
            seen.add(e['poi_id'])
            if e['start'] < clock:
                errors.append(f'{poi.name}: bắt đầu trước khi tới')
            if not any(a <= e['start'] and e['end'] <= b for a, b in poi.intervals(day.weekday)):
                errors.append(f'{poi.name}: ngoài giờ mở cửa')
            for slot in e.get('onsite_meals') or []:
                if slot not in poi.onsite_meals or not config.allows_onsite(g.requirements, d['day'], slot):
                    errors.append(f"{poi.name}: bữa nội khu {slot} không phù hợp yêu cầu")
            if e['kind'] in config.MEALS:
                lo, hi, dur = config.MEALS[e['kind']]
                if not lo <= e['start'] <= hi:
                    errors.append(f'{poi.name}: ăn {e["kind"]} lúc {to_clock(e["start"])} ngoài khung')
            clock = e['end']
        for meal in d['missing_meals']:
            errors.append(f'ngày {d["day"]}: thiếu bữa {meal}')
    costs = plan['costs']
    if abs(costs['total'] - sum(v for k, v in costs.items() if k != 'total')) > 1:
        errors.append('tổng chi phí không khớp')
    return errors


def verify(store, g, plan):
    reqs = [requirement(store, g, plan, r) for r in g.requirements]
    env = environment(store, g, plan)
    hard = [x for x in reqs if x['kind'] == 'hard']
    return {'requirements': reqs, 'environment_errors': env,
            'hard_passed': sum(x['status'] == 'pass' for x in hard), 'hard_total': len(hard),
            'hard_unverified': sum(x['status'] == 'unverified' for x in hard),
            'environment_ok': not env, 'all_hard_ok': all(x['status'] == 'pass' for x in hard)}
