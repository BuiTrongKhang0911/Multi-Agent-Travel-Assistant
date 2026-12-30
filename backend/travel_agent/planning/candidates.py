"""Shrink the knowledge base to a solver-sized candidate set. Pure code, no LLM.

Static requirements (avoid, global only, price caps, hotel star/features/near) remove items here; every
other requirement is left to the solver. Required named places are always kept.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from travel_agent.planning.kb.ticket_select import select_ticket, visit_prices
from travel_agent.planning import config
from travel_agent.planning.kb import travel
from travel_agent.shared.labels import tagging as labels

ZONE_OF_TAG = {'cong_vien_nuoc': 'khu_nuoc'}


@dataclass
class TicketOption:
    variant: str | None
    total_vnd: int
    covers: list
    min_minutes: int
    max_minutes: int
    estimate: bool
    max_person_vnd: int = 0      # most expensive ticket of one member of the party (price caps are per person)
    violates: list = field(default_factory=list)  # price_cap ids broken (kept only for required places)


def max_person(plan):
    """Highest single-person ticket of a select_ticket plan."""
    return int(round(max((x.get('amount_vnd') or 0 for x in plan.get('per_person') or []), default=0)))


@dataclass
class HotelOption:
    poi: object
    room: dict
    rooms: int
    nights: int
    cost_vnd: int
    estimate: bool
    violates: list = field(default_factory=list)   # hard requirement ids this option breaks (relaxed pool only)


@dataclass
class Candidates:
    sights: list = field(default_factory=list)
    tickets: dict = field(default_factory=dict)    # (sight id, day index) -> [TicketOption]
    foods: list = field(default_factory=list)
    hotels: list = field(default_factory=list)     # [HotelOption]
    hotels_relaxed: bool = False                   # no option meets every hotel requirement; see HotelOption.violates
    food_violates: dict = field(default_factory=dict)   # required restaurant id -> price_cap ids it breaks
    excluded: dict = field(default_factory=dict)   # poi id -> reason
    notes: list = field(default_factory=list)


def _global(r):
    s = (r['params'].get('scope') or {})
    return not s.get('days') and not s.get('meals')


def _required_ids(g, target, store=None):
    """Named places the target must keep. `order` endpoints are places on the route, so they belong to the
    target whose role they have (never to the hotel)."""
    out = set()
    role = labels.ROLE_OF_TARGET[target]
    for r in g.hard():
        p = r['params']
        if r['template'] == 'visit' and p.get('target', 'sight') == target:
            out |= set(g.resolved.get(p['name'], [])[:1])
        if r['template'] == 'order' and target != 'hotel':
            ids = set(g.resolved.get(p['first'], [])[:1]) | set(g.resolved.get(p['second'], [])[:1])
            out |= {pid for pid in ids if store is None or store.pois[pid].role == role}
    return out


def _named_ids(g, target, store=None):
    """Places the user asks for BY NAME: visit/order endpoints, and names in a count that needs at least one.
    They are never removed by a static avoid/only filter: if such a filter also hits them, the requests
    contradict each other and the solver must see both to report the conflict."""
    out = _required_ids(g, target, store)
    for r in g.hard():
        p = r['params']
        required_count = r['template'] == 'count' and p.get('op') in ('>=', '==') and p.get('k', 0) >= 1
        linked_only = r['template'] == 'only' and r['id'] in g.locked_requirements
        if p.get('target', 'sight') == target and (required_count or linked_only):
            for name in (p.get('filter') or {}).get('names') or []:
                out |= set(g.resolved.get(name, [])[:1])
    return out


def _excepted(g, r):
    return {pid for n in r['params'].get('except_names') or [] for pid in g.resolved.get(n, [])}


def has_zone_tickets(poi):
    return any(c.get('covers') for c in poi.raw.get('costs') or [])


def zone_only(flt, poi):
    """The filter is about ticket zones: the solver decides per ticket option, so never exclude statically."""
    flt = flt or {}
    if flt.get('zones'):
        return True
    tags = set(flt.get('tags') or [])
    return bool(tags) and tags <= set(ZONE_OF_TAG) and not flt.get('dishes') and not flt.get('names') \
        and has_zone_tickets(poi)


def _wanted_by_a_count(store, g, target, poi):
    """True when a hard 'at least one' count of this target needs this POI's kind (its filter matches the POI).
    Such a POI is never removed by a static avoid/only filter: if both apply, the user asked for something and
    excluded it at once, and only the solver (which enforces avoid/only on every node) can report that conflict."""
    for r in g.hard():
        p = r['params']
        flt = p.get('filter') or {}
        if r['template'] == 'count' and p.get('target', 'sight') == target and p.get('op') in ('>=', '==') \
                and p.get('k', 0) >= 1 and any(flt.get(k) for k in ('tags', 'dishes', 'names', 'new_tags', 'area')) \
                and labels.matches(store, target, poi, flt, resolved=g.resolved):
            return True
    return False


def _static_ok(store, g, target, poi, required):
    """(ok, reason) for avoid / global-only requirements. Places the user named (required) and POIs a positive
    count asks for stay in the pool even when a filter hits them: the solver enforces the filter, so a real
    contradiction shows up as a conflict instead of a silently empty pool."""
    for r in g.hard():
        p = r['params']
        if p.get('target', 'sight') != target or r['template'] == 'custom':
            continue
        if target == 'hotel' and r['template'] in ('only', 'avoid'):
            continue  # area filters may also match a specific room; check while selecting room options
        if r['template'] in ('avoid', 'only') and poi.id not in required and \
                labels.unknown(store, target, poi, p.get('filter')):
            return False, f'unknown_label:{r["id"]}'      # Gemini gave no answer: never guess for avoid/only
        if target == 'sight' and zone_only(p.get('filter'), poi):
            continue
        if r['template'] == 'avoid' and _global(r) and poi.id not in _excepted(g, r) and \
                labels.matches(store, target, poi, p.get('filter'), resolved=g.resolved):
            if target != 'hotel' and (poi.id in required or _wanted_by_a_count(store, g, target, poi)):
                continue
            return False, f'avoid:{r["id"]}'
        if r['template'] == 'only' and _global(r) and \
                not labels.matches(store, target, poi, p.get('filter'), resolved=g.resolved):
            if poi.id in required or (target != 'hotel' and _wanted_by_a_count(store, g, target, poi)):
                continue
            return False, f'only:{r["id"]}'
    return True, None


def _price_caps(g, target, unit):
    """Price caps that can be applied before a meal is assigned to a particular slot."""
    return [(r['id'], r['params']['amount']) for r in g.hard()
            if r['template'] == 'price_cap' and r['params'].get('target') == target and r['params'].get('unit') == unit
            and (target != 'meal' or (_global(r) and not r['params'].get('filter')))]


def _price_cap(g, target, unit):
    caps = [amount for _, amount in _price_caps(g, target, unit)]
    return min(caps) if caps else None


def _broken_caps(caps, value):
    return [rid for rid, amount in caps if value is not None and value > amount]


def _covers_needed(g, poi):
    zones = set()
    for r in g.requirements:
        tags = set(((r['params'].get('filter') or {}).get('tags')) or [])
        for tag, zone in ZONE_OF_TAG.items():
            if tag in tags and poi.labels.get(tag) == 'D':
                zones.add(zone)
    return zones


def ticket_options(poi, day, people, zones_wanted):
    """One option per ticket package that admits the whole party on that weekday."""
    variants = {c.get('variant') for _, c in visit_prices(poi.raw, day.weekday)
                if c.get('variant') not in ('su_kien', 'ngoai_canh')}
    out, seen = [], set()
    for variant in variants or {None}:
        plan = select_ticket(poi.raw, people, weekday=day.weekday, variant=variant)
        if plan is None or (plan['variant'], plan['total_vnd']) in seen:
            continue
        seen.add((plan['variant'], plan['total_vnd']))
        lo, hi = poi.duration_for(plan['variant'])
        items = [poi.raw['costs'][x['item']] for x in plan['per_person']]
        out.append(TicketOption(plan['variant'], int(round(plan['total_vnd'])), plan['covers'], int(lo), int(hi),
                                any(c.get('type') == 'estimated_spending' or (c.get('price_basis') or '').startswith('project_')
                                    for c in items)
                                or any(x.get('assumed_residency') for x in plan['per_person']),
                                max_person(plan)))
    if not out:     # free place or no package data: default ticket for everybody
        plan = select_ticket(poi.raw, people, weekday=day.weekday)
        if plan:
            lo, hi = poi.duration
            out.append(TicketOption(plan['variant'], int(round(plan['total_vnd'])), plan['covers'], int(lo), int(hi),
                                    False, max_person(plan)))
    if zones_wanted:   # keep options that give the wanted zone first; keep others for other requirements
        out.sort(key=lambda o: (not zones_wanted <= set(o.covers or ()), o.total_vnd))
    return out


def _open_on(poi, day):
    lo, _ = poi.duration
    return any(min(b, day.end) - max(a, day.start) >= (lo or 0) for a, b in poi.intervals(day.weekday))


def fits_meal(poi, day, meal):
    lo, hi, duration = config.MEALS[meal]
    return poi.meal_periods.get(meal) is not False and any(
        max(start, lo, day.start) + duration <= min(end, day.end)
        and max(start, lo, day.start) <= hi for start, end in poi.intervals(day.weekday)
    )


def slot_rules(g, target, day, meal=None):
    """Rules that can be checked on a single POI before the solver builds a route."""
    for rule in g.hard():
        params = rule['params']
        if params.get('target') != target:
            continue
        scope = params.get('scope') or {}
        if scope.get('days') and day.index not in scope['days']:
            continue
        if scope.get('meals') and meal not in scope['meals']:
            continue
        kind = rule['template']
        if kind in ('only', 'avoid', 'near') or (kind == 'price_cap' and target == 'meal'):
            yield rule


def fits_rules(store, g, poi, rules):
    """Prefer strict candidates, retaining alternatives for conflict diagnosis."""
    for rule in rules:
        params = rule['params']
        target = params['target']
        flt = params.get('filter')
        if target == 'sight' and zone_only(flt, poi):
            continue
        matched = labels.matches(store, target, poi, flt, resolved=g.resolved)
        kind = rule['template']
        if not matched:
            if kind == 'only':
                return False
            continue
        if kind == 'avoid' and poi.id not in _excepted(g, rule):
            return False
        if kind == 'price_cap':
            price = (poi.dish_price or poi.meal_cost) if params['unit'] == 'dish' else poi.meal_cost
            if price is None or price > params['amount']:
                return False
        if kind == 'near' and params['place'] != 'hotel':
            ids = g.resolved.get(params['place'])
            if ids:
                ref = store.pois[ids[0]]
                if travel.haversine_km((poi.lat, poi.lon), (ref.lat, ref.lon)) > params['km']:
                    return False
    return True


def select(store, g):
    c = Candidates()
    req_sights = _named_ids(g, 'sight', store)
    ticket_caps = _price_caps(g, 'sight', 'person')
    cap_ticket = min((a for _, a in ticket_caps), default=None)
    # ------------------------------------------------------------------ sights
    pool = []
    for poi in store.by_role('sightseeing'):
        ok, why = _static_ok(store, g, 'sight', poi, req_sights)
        if not ok:
            c.excluded[poi.id] = why
            continue
        zones = _covers_needed(g, poi)
        any_day = False
        for day in g.days:
            if not _open_on(poi, day):
                continue
            options = ticket_options(poi, day, g.people, zones)
            if cap_ticket is not None:
                within = [o for o in options if o.max_person_vnd <= cap_ticket]
                if not within and poi.id in req_sights:
                    # a required place over the ticket cap stays, so the solver can name the conflict
                    for o in options:
                        o.violates = _broken_caps(ticket_caps, o.max_person_vnd)
                    within = options
                options = within
            if options:
                c.tickets[(poi.id, day.index)] = options
                any_day = True
        if any_day:
            pool.append(poi)
        else:
            c.excluded[poi.id] = 'closed_or_no_ticket_for_party'
    by_id = {p.id: p for p in pool}
    chosen = {pid: by_id[pid] for pid in req_sights if pid in by_id}
    for pid in req_sights - set(chosen):
        c.notes.append(f'Địa điểm bắt buộc {store.pois[pid].name} không mở cửa hoặc không có vé phù hợp trong chuyến.')
    for r in g.requirements:
        p = r['params']
        if p.get('target', 'sight') != 'sight' or not p.get('filter') or r['template'] == 'avoid':
            continue
        hits = sorted((x for x in pool if labels.matches(store, 'sight', x, p['filter'], resolved=g.resolved)),
                      key=lambda x: -x.quality)
        scope = p.get('scope') or {}
        for day in g.days:
            if scope.get('days') and day.index not in scope['days']:
                continue
            rules = list(slot_rules(g, 'sight', day))
            available = [x for x in hits if (x.id, day.index) in c.tickets]
            available.sort(key=lambda x: not fits_rules(store, g, x, rules))
            for x in available[:max(config.LABEL_TOP_PER_TAG, p.get('k') or 0)]:
                chosen.setdefault(x.id, x)
    by_type = {}
    for x in sorted(pool, key=lambda x: -x.quality):
        by_type.setdefault(x.main_type, []).append(x)
    while len(chosen) < config.MAX_SIGHT_CANDIDATES and any(by_type.values()):
        for t in list(by_type):
            if by_type[t]:
                x = by_type[t].pop(0)
                chosen.setdefault(x.id, x)
            if len(chosen) >= config.MAX_SIGHT_CANDIDATES:
                break
    for day in g.days:
        rules = list(slot_rules(g, 'sight', day))
        if rules:
            available = [x for x in pool if (x.id, day.index) in c.tickets and fits_rules(store, g, x, rules)]
            for x in sorted(available, key=lambda x: -x.quality)[:config.LABEL_TOP_PER_TAG]:
                chosen.setdefault(x.id, x)
    c.sights = list(chosen.values())
    # ------------------------------------------------------------------ foods
    req_foods = _named_ids(g, 'meal', store)
    person_caps, dish_caps = _price_caps(g, 'meal', 'person'), _price_caps(g, 'meal', 'dish')
    fpool = []
    for f in store.by_role('food'):
        if not f.serves_main_meal:
            continue
        ok, why = _static_ok(store, g, 'meal', f, req_foods)
        broken = _broken_caps(person_caps, f.meal_cost or 0) + _broken_caps(dish_caps, f.dish_price or f.meal_cost or 0)
        if ok and broken:
            if f.id in req_foods:
                c.food_violates[f.id] = broken     # kept: the solver names the conflict with the named restaurant
            else:
                ok, why = False, 'price_cap:' + ','.join(broken)
        if ok:
            fpool.append(f)
        else:
            c.excluded[f.id] = why
    fchosen = {f.id: f for f in fpool if f.id in req_foods}
    for day in g.days:
        for meal in day.meals:
            rules = list(slot_rules(g, 'meal', day, meal))
            available = [f for f in fpool if fits_meal(f, day, meal)]
            available.sort(key=lambda f: (not fits_rules(store, g, f, rules), -f.quality))
            for f in available[:10]:
                fchosen.setdefault(f.id, f)
            for r in g.requirements:
                p = r['params']
                if p.get('target') != 'meal' or not p.get('filter') or r['template'] == 'avoid':
                    continue
                scope = p.get('scope') or {}
                if scope.get('days') and day.index not in scope['days']:
                    continue
                if scope.get('meals') and meal not in scope['meals']:
                    continue
                hits = [f for f in available if labels.matches(store, 'meal', f, p['filter'], resolved=g.resolved)]
                for f in hits[:12]:
                    fchosen.setdefault(f.id, f)
    for s in c.sights:                     # two good restaurants near every candidate sight
        near = sorted(fpool, key=lambda f: travel.haversine_km((s.lat, s.lon), (f.lat, f.lon)) - f.quality / 100)
        for f in near[:2]:
            fchosen.setdefault(f.id, f)
    for f in sorted(fpool, key=lambda f: -f.quality):
        if len(fchosen) >= config.MAX_FOOD_CANDIDATES:
            break
        fchosen.setdefault(f.id, f)
    c.foods = list(fchosen.values())
    # ------------------------------------------------------------------ hotels
    nights = max(0, len(g.days) - 1)
    if nights:
        c.hotels, c.hotels_relaxed = _hotels(store, g, c.sights, nights)
        if not c.hotels:
            c.notes.append('Không có khách sạn nào có phòng phù hợp cho đoàn.')
        elif c.hotels_relaxed:
            c.notes.append('Không có khách sạn nào thỏa mọi điều kiện lưu trú; các phương án lưu trú đều phải nới '
                           'ít nhất một yêu cầu.')
    return c


def _count_ok(n, p):
    return n >= p['k'] if p['op'] == '>=' else n <= p['k'] if p['op'] == '<=' else n == p['k']


def _hotel_static_violations(store, g, h, req, visit_ids, star, near):
    """Hotel-level requirement ids broken by hotel h, whatever the room."""
    out = []
    ok, why = _static_ok(store, g, 'hotel', h, req)
    if not ok:
        out.append(why.split(':', 1)[1])                       # 'avoid:r3' / 'only:r3' / 'unknown_label:r3'
    if req and h.id not in req:
        out += visit_ids
    value, _status = h.star
    out += [r['id'] for r in star if value is None or (r['params'].get('min') and value < r['params']['min'])
            or (r['params'].get('max') and value > r['params']['max'])]
    for r in near:
        ids = g.resolved.get(r['params']['place'], [])
        if ids and travel.haversine_km((h.lat, h.lon), (store.pois[ids[0]].lat, store.pois[ids[0]].lon)) > r['params']['km']:
            out.append(r['id'])
    return out


def _hotels(store, g, sights, nights):
    """(options, relaxed). Each hotel keeps its cheapest room option that meets every hotel requirement.
    When no hotel can, the pool is relaxed: each hotel keeps the option breaking the fewest requirements (ids in
    HotelOption.violates), mixing the different ways of breaking them, so the solver can name a minimal conflict
    (unsat core) and still propose the closest plan."""
    req = _required_ids(g, 'hotel', store)
    hard = g.hard()
    visit_ids = [r['id'] for r in hard if r['template'] == 'visit' and r['params'].get('target') == 'hotel']
    star = [r for r in hard if r['template'] == 'hotel_star']
    has = [r for r in hard if r['template'] == 'hotel_has']
    near = [r for r in hard if r['template'] == 'near' and r['params'].get('target') == 'hotel']
    counts = [r for r in hard if r['template'] == 'count' and r['params'].get('target') == 'hotel']
    room_rules = [r for r in hard if r['template'] in ('only', 'avoid')
                  and r['params'].get('target') == 'hotel' and _global(r)]
    room_caps, group_caps = _price_caps(g, 'hotel', 'night_room'), _price_caps(g, 'hotel', 'night_group')
    budget = [(r['id'], r['params']['amount']) for r in hard if r['template'] == 'budget'
              and r['params']['category'] == 'hotel']
    center = ((sum(s.lat for s in sights) / len(sights), sum(s.lon for s in sights) / len(sights))
              if sights else (10.7798, 106.6990))
    best = {}
    for h in store.by_role('lodging'):
        static = _hotel_static_violations(store, g, h, req, visit_ids, star, near)
        for room in h.rooms:
            broken = list(static)
            broken += [r['id'] for r in has
                       if not all(labels.hotel_tag_ok(store, h, t, room) for t in r['params'].get('tags') or [])]
            cap = room['room']['capacity_adults'] or 2
            count = math.ceil(g.travelers / cap)
            price = room['amount'] if room.get('amount') is not None else (room['range']['min_amount'] + room['range']['max_amount']) / 2
            total = int(round(price * count * nights))
            broken += _broken_caps(room_caps, price) + _broken_caps(group_caps, price * count) + _broken_caps(budget, total)
            broken += [r['id'] for r in counts if not _count_ok(int(labels.matches(
                store, 'hotel', h, r['params'].get('filter'), resolved=g.resolved, room=room)), r['params'])]
            for r in room_rules:
                flt = r['params'].get('filter') or {}
                hit = labels.matches(store, 'hotel', h, flt, resolved=g.resolved, room=room)
                if ((r['template'] == 'only' and (not hit or labels.unknown(store, 'hotel', h, flt, room)))
                        or (r['template'] == 'avoid' and h.id not in _excepted(g, r)
                            and (hit or labels.unknown(store, 'hotel', h, flt, room)))):
                    broken.append(r['id'])
            est = (room.get('price_basis') or '').startswith('project_') or room['room'].get('capacity_basis') == 'imputed_peer'
            option = HotelOption(h, room, count, nights, total, est, sorted(set(broken)))
            current = best.get(h.id)
            if current is None or (len(option.violates), option.cost_vnd) < (len(current.violates), current.cost_vnd):
                best[h.id] = option
    options = list(best.values())
    if not options:
        return [], False
    max_cost = max(o.cost_vnd for o in options) or 1

    def score(o):
        dist = travel.haversine_km((o.poi.lat, o.poi.lon), center)
        return o.poi.quality - 6 * dist - 25 * o.cost_vnd / max_cost - (8 if o.estimate else 0)
    strict = sorted((o for o in options if not o.violates), key=score, reverse=True)

    def mixed(pool, limit, key):
        """Round-robin over violation patterns, fewest violations first, best `key` inside a pattern."""
        groups = {}
        for o in sorted(pool, key=lambda o: (len(o.violates), key(o))):
            groups.setdefault(tuple(o.violates), []).append(o)
        ordered, queues = [], list(groups.values())
        while queues and len(ordered) < limit:
            for q in list(queues):
                ordered.append(q.pop(0))
                if not q:
                    queues.remove(q)
                if len(ordered) >= limit:
                    break
        return ordered

    violating = [o for o in options if o.violates]
    if strict:
        # A few cheap options that break a lodging requirement ride along: a strict solve never picks them (their
        # requirement guards are on), but a conflict check or a relaxed plan can trade e.g. "5 sao" for the budget.
        return (strict[:config.MAX_HOTEL_CANDIDATES]
                + mixed(violating, config.HOTEL_ALTERNATIVES, key=lambda o: o.cost_vnd)), False
    return mixed(violating, config.MAX_HOTEL_CANDIDATES_RELAXED, key=lambda o: -score(o)), True
