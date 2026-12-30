"""One declarative CP-SAT model for the whole trip: hotel choice, sights + ticket package per day, route order,
start times and durations, meals (restaurant or on-site), costs and every requirement template.

Units: minutes from midnight, VND as integers. Requirements are enforced through literals so the same model
can (a) solve strictly, (b) explain infeasibility with an unsat core, (c) produce a best-effort plan where
hard requirements become heavily penalised soft ones.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field, replace

from travel_agent.planning import config
from travel_agent.planning.candidates import ZONE_OF_TAG, fits_meal, fits_rules, slot_rules
from travel_agent.planning.kb import travel
from travel_agent.shared.labels import tagging as labels
from travel_agent.planning.text import to_min

BIG_HARD = 5_000_000          # relax mode: penalty per violated hard requirement
FOODS_PER_MEAL = 10           # best restaurants by quality per meal slot
FOODS_NEAR_MEAL = 6           # plus the best by quality minus distance to the nearest candidate sight


@dataclass
class Node:
    kind: str                 # depot | sight | food
    poi: object = None
    meal: str | None = None
    options: list = field(default_factory=list)
    present: object = None
    start: object = None
    dur: object = None
    opt: list = field(default_factory=list)       # option literals (sight)
    onsite: dict = field(default_factory=dict)    # meal -> literal (sight with on-site dining)
    lo: int = 0               # earliest start
    hi: int = 0               # latest end
    min_dur: int = 0
    access: int = 0


class TripModel:
    def __init__(self, store, g, cands, *, mode='strict', previous=None, exclude_sets=(), cuts=(), seconds=None,
                 relaxed_ids=()):
        """relaxed_ids: hard requirements dropped from a strict model (conflict minimisation)."""
        from ortools.sat.python import cp_model
        self.cp = cp_model
        self.m = cp_model.CpModel()
        self.store, self.g, self.c = store, g, cands
        self.mode = mode                         # strict | diagnose | relax
        self.previous = previous or {}
        self.exclude_sets = list(exclude_sets)
        self.cuts = list(cuts)                   # exact plans forbidden after a failed custom requirement
        self.seconds = seconds or config.SOLVER_SECONDS
        self.day_trip = len(g.days) == 1 or not cands.hotels
        self.hotels = cands.hotels if not self.day_trip else []
        self.h = [self.m.NewBoolVar(f'h{k}') for k in range(len(self.hotels))]
        self.days = {}                           # day index -> list[Node]
        self.arcs = {}                           # day index -> {(i, j): lit}
        self.depot_arcs = {}                     # (day, i, j) -> [(k, lit)]
        self.travel_terms, self.fare_terms = [], []
        self.cost = {'hotel': [], 'tickets': [], 'food': [], 'transport': []}
        self.objective = []
        self.guards = {}                         # requirement id -> literal
        self.req_by_id = {r['id']: r for r in g.requirements}
        self.relaxed_ids = set(relaxed_ids)
        self.missing_meal = []                   # (day, meal, lit)
        self.day_travel = {}
        # Strict solves use the day windows with every day_window requirement applied (smaller model). Diagnose,
        # relax and strict-with-a-dropped-day_window solve on the wider window and enforce day_window through its
        # guard, so the requirement can be named in a conflict or relaxed.
        wide = mode != 'strict' or any(self.req_by_id.get(rid, {}).get('template') == 'day_window'
                                       for rid in self.relaxed_ids)
        # The wide window also brings its meals: dropping "về trước 10h" makes lunch and dinner possible again.
        self.model_days = [replace(day, start=day.base_start, end=day.base_end, meals=day.base_meals,
                                   env_meals=day.base_env_meals)
                           if wide and day.base_start is not None else day for day in g.days]

    # ------------------------------------------------------------------------------------ helpers
    def lit_true(self):
        if not hasattr(self, '_true'):
            self._true = self.m.NewConstant(1)
        return self._true

    def guard(self, r):
        """Literal that must be true for requirement r to be enforced."""
        if r['id'] in self.guards:
            return self.guards[r['id']]
        lit = self.m.NewBoolVar(f"req_{r['id']}")
        if r['kind'] == 'soft':
            self.objective.append(-config.W_SOFT_REQUIREMENT * r.get('priority', 2) * (1 - lit))
        elif r['id'] in self.relaxed_ids:
            pass                                 # dropped for this solve: the literal is free
        elif self.mode == 'strict':
            self.m.Add(lit == 1)
        elif self.mode == 'relax' and r['id'] in self.g.locked_requirements:
            self.m.Add(lit == 1)
        elif self.mode == 'relax':
            self.objective.append(-BIG_HARD * (1 - lit))
        self.guards[r['id']] = lit
        return lit

    def _sight_km(self, f):
        """Straight-line km from a restaurant to the nearest candidate sight (cached)."""
        cache = self.__dict__.setdefault('_near_cache', {})
        if f.id not in cache:
            cache[f.id] = min((travel.haversine_km((f.lat, f.lon), (s.lat, s.lon)) for s in self.c.sights),
                              default=0.0)
        return cache[f.id]

    def leg(self, a, b, minute=None):
        bucket = 'average' if minute is None else travel.bucket_of(minute)
        return travel.between(a, b, bucket)

    def forbid_unless_relaxed(self, lit, rids):
        """lit may be true only when every requirement in rids is relaxed (its guard is false)."""
        for rid in rids:
            r = self.req_by_id.get(rid)
            if r is not None:
                self.m.Add(lit == 0).OnlyEnforceIf(self.guard(r))
            else:
                self.m.Add(lit == 0)

    # ------------------------------------------------------------------------------------ build
    def build(self):
        g, c = self.g, self.c
        if self.hotels:
            self.m.AddExactlyOne(self.h)
            for k, o in enumerate(self.hotels):
                self.cost['hotel'].append(o.cost_vnd * self.h[k])
                self.objective.append(int(o.poi.quality * config.W_HOTEL_QUALITY) * self.h[k])
                self.forbid_unless_relaxed(self.h[k], o.violates)      # relaxed hotel pool only
        required_foods = {pid for r in g.hard() if r['template'] == 'visit' and r['params'].get('target') == 'meal'
                          for pid in g.resolved.get(r['params']['name'], [])[:1]}
        required_foods.update(pid for r in g.hard() if r['id'] in g.locked_requirements
                              and r['params'].get('target') == 'meal' and r['template'] in ('count', 'only')
                              for name in (r['params'].get('filter') or {}).get('names') or []
                              for pid in g.resolved.get(name, []))
        meal_filters = [r['params'].get('filter') for r in g.requirements
                        if r['params'].get('target') == 'meal' and r['params'].get('filter')]
        for day in self.model_days:
            nodes = [Node('depot', lo=day.start, hi=day.end)]
            for s in c.sights:
                options = c.tickets.get((s.id, day.index))
                node = self._sight_node(day, s, options) if options else None
                if node:
                    nodes.append(node)
            for meal in day.meals:
                fit = [f for f in c.foods if fits_meal(f, day, meal)]
                rules = list(slot_rules(g, 'meal', day, meal))
                ranked = sorted(fit, key=lambda f: (not fits_rules(self.store, g, f, rules), -f.quality))
                keep = {f.id for f in ranked[:FOODS_PER_MEAL]}
                # plus restaurants close to the candidate sights, so a meal does not force a long detour
                keep |= {f.id for f in sorted(fit, key=lambda f: (-(f.quality - config.W_FOOD_NEAR_KM
                                                                      * self._sight_km(f)), f.id))[:FOODS_NEAR_MEAL]}
                keep |= {f.id for f in fit if f.id in required_foods}
                for flt in meal_filters:
                    hits = [f.id for f in ranked
                            if labels.matches(self.store, 'meal', f, flt, resolved=g.resolved)]
                    keep |= set(hits[:6])
                for f in fit:
                    node = self._food_node(day, f, meal) if f.id in keep else None
                    if node:
                        nodes.append(node)
            self.days[day.index] = nodes
            self._route(day, nodes)
            self._meal_cover(day, nodes)
            pace = config.PACE_MAX_VISITS[g.spec['core']['pace']]
            self.m.Add(sum(n.present for n in nodes if n.kind == 'sight') <= pace)
        self._uniqueness()
        self._diversity()
        for r in g.requirements:
            self._requirement(r)
        self._budget_terms()
        self._previous_plan()
        for cut in self.cuts:
            lits = [n.present for d, nodes in self.days.items() for n in nodes
                    if n.kind != 'depot' and (d, n.poi.id) in cut['nodes']]
            lits += [self.h[k] for k, o in enumerate(self.hotels) if o.poi.id == cut['hotel']]
            if len(lits) == len(cut['nodes']) + (1 if cut['hotel'] else 0):
                self.m.Add(sum(lits) <= len(lits) - 1)
        for chosen in self.exclude_sets:
            lits = [n.present for nodes in self.days.values() for n in nodes if n.kind == 'sight' and n.poi.id in chosen]
            if len(chosen) >= 2:
                self.m.Add(sum(lits) <= len(chosen) - 2)
        self.objective.append(-config.W_TRAVEL_MINUTE * sum(self.travel_terms))
        self.m.Maximize(sum(self.objective))

    def _sight_node(self, day, s, options):
        n = Node('sight', poi=s, options=options, access=config.ACCESS_MINUTES)
        n.min_dur = min(o.min_minutes for o in options)
        windows = [(max(a, day.start), min(b, day.end)) for a, b in s.intervals(day.weekday)]
        windows = [(a, b) for a, b in windows if b - a >= n.min_dur]
        if not windows:
            return None
        n.present = self.m.NewBoolVar(f's_{s.id}_{day.index}')
        n.opt = [self.m.NewBoolVar(f'o_{s.id}_{day.index}_{i}') for i in range(len(options))]
        self.m.Add(sum(n.opt) == n.present)
        # A short market visit excludes time spent eating. Only extend it for selected meals.
        market = s.category.endswith('_market')
        slots = {meal: config.MEALS[meal] for meal in s.onsite_meals
                 if meal in day.meals and config.allows_onsite(self.g.requirements, day.index, meal)}
        for meal in slots:
            n.onsite[meal] = self.m.NewBoolVar(f'on_{s.id}_{day.index}_{meal}')
        extra = sum(slots[m][2] * lit for m, lit in n.onsite.items()) if market else 0
        max_dur = max(o.max_minutes for o in options) + (sum(v[2] for v in slots.values()) if market else 0)
        n.lo, n.hi = min(a for a, _ in windows), max(b for _, b in windows)
        n.start = self.m.NewIntVar(day.start, day.end, f'st_{s.id}_{day.index}')
        n.dur = self.m.NewIntVar(0, max_dur, f'du_{s.id}_{day.index}')
        self.m.Add(n.dur == 0).OnlyEnforceIf(n.present.Not())
        for lit, o in zip(n.opt, options):
            self.m.Add(n.dur >= o.min_minutes + extra).OnlyEnforceIf(lit)
            self.m.Add(n.dur <= o.max_minutes + extra).OnlyEnforceIf(lit)
            self.cost['tickets'].append(o.total_vnd * lit)
            self.forbid_unless_relaxed(lit, o.violates)      # a required place over the ticket cap
        self._windows(n, windows, f'{s.id}_{day.index}')
        # concave visit value: first half of the typical range counts fully, the rest at 40%
        base_lo, base_hi = s.duration
        mid = int((base_lo + base_hi) / 2)
        d1 = self.m.NewIntVar(0, mid, '')
        d2 = self.m.NewIntVar(0, max_dur, '')
        self.m.Add(d1 + d2 + extra == n.dur)
        q = int(round(s.quality))
        self.objective.append(config.W_VISIT_VALUE * q * d1 + int(0.4 * config.W_VISIT_VALUE * q) * d2)
        # on-site meals
        for meal, lit in n.onsite.items():
            lo, hi, dur = slots[meal]
            self.m.AddImplication(lit, n.present)
            self.m.Add(n.start + n.dur >= lo + dur).OnlyEnforceIf(lit)
            self.m.Add(n.start <= hi).OnlyEnforceIf(lit)
            self.m.Add(n.dur >= dur + (min(30, n.min_dur) if market else 30)).OnlyEnforceIf(lit)
            cost = int(round((s.onsite_cost or 0) * self.g.travelers))
            self.cost['food'].append(cost * lit)
        return n

    def _food_node(self, day, f, meal):
        lo, hi, dur = config.MEALS[meal]
        n = Node('food', poi=f, meal=meal, min_dur=dur)
        windows = [(max(a, day.start), min(b, day.end)) for a, b in f.intervals(day.weekday)]
        windows = [(a, b) for a, b in windows if b - max(a, lo) >= dur and max(a, lo) <= hi]
        if not windows:
            return None
        n.present = self.m.NewBoolVar(f'f_{f.id}_{day.index}_{meal}')
        n.start = self.m.NewIntVar(max(lo, day.start), min(hi, day.end), f'fs_{f.id}_{day.index}_{meal}')
        n.dur = self.m.NewIntVar(0, dur, '')
        self.m.Add(n.dur == dur).OnlyEnforceIf(n.present)
        self.m.Add(n.dur == 0).OnlyEnforceIf(n.present.Not())
        n.lo, n.hi = max(lo, day.start), min(hi + dur, day.end)
        self._windows(n, windows, f'{f.id}_{day.index}_{meal}')
        self.forbid_unless_relaxed(n.present, self.c.food_violates.get(f.id, ()))   # named restaurant over a cap
        self.cost['food'].append(int(round((f.meal_cost or 0) * self.g.travelers)) * n.present)
        self.objective.append(config.W_FOOD_QUALITY * int(round(f.quality)) * n.present)
        return n

    def _windows(self, n, windows, tag):
        lits = []
        for i, (a, b) in enumerate(windows):
            lit = self.m.NewBoolVar(f'w_{tag}_{i}')
            self.m.Add(n.start >= a).OnlyEnforceIf(lit)
            self.m.Add(n.start + n.dur <= b).OnlyEnforceIf(lit)
            lits.append(lit)
        self.m.Add(sum(lits) == n.present)

    def _depot_leg(self, k, node, to_node=True):
        """(minutes, km) between hotel k and a node; zero for day trips (open start and end)."""
        if not self.hotels:
            return 0, 0.0
        hotel = self.hotels[k].poi
        return self.leg(hotel, node.poi) if to_node else self.leg(node.poi, hotel)

    def _route(self, day, nodes):
        m = self.m
        arcs, circuit = {}, []
        depart = m.NewIntVar(day.start, day.end, f'dep_{day.index}')
        back = m.NewIntVar(day.start, day.end, f'ret_{day.index}')
        nodes[0].present, nodes[0].start = self.lit_true(), depart
        travel_today, fares = [], []
        empty = m.NewBoolVar(f'empty_{day.index}')
        circuit.append((0, 0, empty))
        self.empty = getattr(self, 'empty', {})
        self.empty[day.index] = empty
        for j, n in enumerate(nodes):
            if j == 0:
                continue
            circuit.append((j, j, n.present.Not()))
        meal_order = {'breakfast': 0, 'lunch': 1, 'dinner': 2}
        for i, a in enumerate(nodes):
            for j, b in enumerate(nodes):
                if i == j:
                    continue
                if a.kind == 'food' and b.kind == 'food' and meal_order[a.meal] >= meal_order[b.meal]:
                    continue
                if i == 0 or j == 0:
                    node = b if i == 0 else a
                    per_hotel = []
                    for k in range(max(1, len(self.hotels))):
                        minutes, km = self._depot_leg(k, node, to_node=(i == 0))
                        per_hotel.append((k, minutes, km))
                    lit = m.NewBoolVar(f'a_{day.index}_{i}_{j}')
                    sub = []
                    for k, minutes, km in per_hotel:
                        sl = m.NewBoolVar('') if self.hotels else lit
                        if self.hotels:
                            m.AddImplication(sl, self.h[k])
                        sub.append((k, sl, minutes, km))
                    if self.hotels:
                        m.Add(sum(s for _, s, _, _ in sub) == lit)
                    self.depot_arcs[(day.index, i, j)] = [(k, sl, minutes) for k, sl, minutes, _ in sub]
                    for k, sl, minutes, km in sub:
                        if i == 0:
                            m.Add(b.start >= depart + minutes + b.access).OnlyEnforceIf(sl)
                        else:
                            m.Add(back >= a.start + a.dur + minutes).OnlyEnforceIf(sl)
                        travel_today.append(minutes * sl)
                        if km:
                            fares.append(travel.fare(km, self.g.travelers) * sl)
                    arcs[(i, j)] = lit
                    circuit.append((i, j, lit))
                    continue
                minutes, km = self.leg(a.poi, b.poi)
                if a.lo + a.min_dur + minutes + b.access > b.hi - b.min_dur:
                    continue      # cannot follow in time
                lit = m.NewBoolVar(f'a_{day.index}_{i}_{j}')
                m.Add(b.start >= a.start + a.dur + minutes + b.access).OnlyEnforceIf(lit)
                arcs[(i, j)] = lit
                circuit.append((i, j, lit))
                travel_today.append(minutes * lit)
                fares.append(travel.fare(km, self.g.travelers) * lit)
        m.AddCircuit(circuit)
        m.Add(back <= day.end)
        m.Add(depart >= day.start)
        self.arcs[day.index] = arcs
        self.travel_terms += travel_today
        self.cost['transport'] += fares
        self.day_travel[day.index] = travel_today
        self.depart = getattr(self, 'depart', {})
        self.back = getattr(self, 'back', {})
        self.depart[day.index], self.back[day.index] = depart, back

    def _meal_cover(self, day, nodes):
        """strict: every meal is served. diagnose: meals of the day window are environment rules (always served);
        a meal that only a meal_slot requirement adds is served while that requirement holds, so the unsat core
        can name it. relax: environment meals are penalised when missing, meal_slot meals follow their guard."""
        env_meals = day.env_meals if day.env_meals is not None else day.meals
        for meal in day.meals:
            served = [n.present for n in nodes if n.kind == 'food' and n.meal == meal]
            served += [n.onsite[meal] for n in nodes if n.kind == 'sight' and meal in n.onsite]
            miss = self.m.NewBoolVar(f'miss_{day.index}_{meal}')
            self.m.Add(sum(served) + miss == 1)
            slots = [r for r in self.g.hard() if r['template'] == 'meal_slot' and r['params'].get('meal') == meal
                     and (not r['params'].get('days') or day.index in r['params']['days'])]
            if self.mode != 'relax' and meal in env_meals:
                self.m.Add(miss == 0)        # every meal of the day window is part of a valid plan (verify checks it)
            for r in slots:                  # strict: guard is 1 unless the meal_slot requirement is dropped
                self.m.Add(miss == 0).OnlyEnforceIf(self.guard(r))
            self.objective.append(-config.W_MISSING_MEAL * miss)
            self.missing_meal.append((day.index, meal, miss))

    def _uniqueness(self):
        by_poi = {}
        for nodes in self.days.values():
            for n in nodes:
                if n.kind != 'depot':
                    by_poi.setdefault(n.poi.id, []).append(n.present)
        for lits in by_poi.values():
            if len(lits) > 1:
                self.m.AddAtMostOne(lits)

    def _diversity(self):
        by_type = {}
        for nodes in self.days.values():
            for n in nodes:
                if n.kind == 'sight':
                    by_type.setdefault(n.poi.main_type, []).append(n.present)
        for lits in by_type.values():
            if len(lits) < 2:
                continue
            p1 = self.m.NewIntVar(0, len(lits), '')
            p2 = self.m.NewIntVar(0, len(lits), '')
            self.m.Add(p1 >= sum(lits) - 1)
            self.m.Add(p2 >= sum(lits) - 2)
            self.objective.append(-config.W_REPEAT_1 * p1 - config.W_REPEAT_2 * p2)

    # ------------------------------------------------------------------------------------ requirement compilation
    def _in_scope(self, scope, day_index, meal=None):
        scope = scope or {}
        if scope.get('days') and day_index not in scope['days']:
            return False
        if meal is not None and scope.get('meals') and meal not in scope['meals']:
            return False
        return True

    def _match_expr(self, target, flt, node):
        """Linear expression (0/1) for 'node is used and matches the filter'. None when it can never match."""
        store, res = self.store, self.g.resolved
        if target == 'sight' and node.kind == 'sight':
            if not labels.matches(store, 'sight', node.poi, flt, resolved=res):
                return None
            explicit = set((flt or {}).get('zones') or [])
            zones = explicit | {ZONE_OF_TAG[t] for t in (flt or {}).get('tags') or [] if t in ZONE_OF_TAG
                                and node.poi.labels.get(t) == 'D'}
            if explicit and not any(o.covers for o in node.options):
                return None              # a place without zone tickets cannot satisfy an explicit zone filter
            if zones and any(o.covers for o in node.options):
                good = [lit for lit, o in zip(node.opt, node.options) if zones <= set(o.covers or ())]
                return sum(good) if good else None
            return node.present
        if target == 'meal' and node.kind == 'food':
            return node.present if labels.matches(store, 'meal', node.poi, flt, resolved=res) else None
        return None

    def _items(self, target, flt, scope):
        """[(day index, meal, expr)] for every candidate item of target in scope that matches flt."""
        out = []
        for d, nodes in self.days.items():
            for n in nodes:
                if n.kind == 'depot' or not self._in_scope(scope, d, n.meal):
                    continue
                e = self._match_expr(target, flt, n)
                if e is not None:
                    out.append((d, n.meal, e))
            if target == 'meal':
                for n in nodes:
                    if n.kind == 'sight':
                        for meal, lit in n.onsite.items():
                            if self._in_scope(scope, d, meal) and labels.matches_onsite(self.store, n.poi, flt):
                                out.append((d, meal, lit))
        return out

    def _all_items(self, target, scope):
        out = []
        for d, nodes in self.days.items():
            for n in nodes:
                if n.kind == ('sight' if target == 'sight' else 'food') and self._in_scope(scope, d, n.meal):
                    out.append((d, n, n.present))
            if target == 'meal':
                for n in nodes:
                    if n.kind == 'sight':
                        for meal, lit in n.onsite.items():
                            if self._in_scope(scope, d, meal):
                                out.append((d, n, lit))
        return out

    def _nodes_of(self, ids, kind='sight'):
        return [(d, n) for d, nodes in self.days.items() for n in nodes if n.kind == kind and n.poi.id in ids]

    def _requirement(self, r):
        p, t = r.get('params') or {}, r['template']
        target = p.get('target', 'sight')
        en = self.guard(r)
        m = self.m
        if t == 'count':
            scope = p.get('scope') or {}
            if target == 'hotel':
                expr = [self.h[k] for k, o in enumerate(self.hotels)
                        if labels.matches(self.store, 'hotel', o.poi, p.get('filter'), resolved=self.g.resolved, room=o.room)]
                groups = [expr]
            elif scope.get('per_day'):
                days = scope.get('days') or list(self.days)
                items = self._items(target, p.get('filter'), {**scope, 'days': None})
                groups = [[e for d, _, e in items if d == day] for day in days]
            else:
                groups = [[e for _, _, e in self._items(target, p.get('filter'), scope)]]
            for exprs in groups:
                total = sum(exprs) if exprs else 0
                op, k = p['op'], p['k']
                if op == '>=':
                    m.Add(total >= k).OnlyEnforceIf(en)
                elif op == '<=':
                    m.Add(total <= k).OnlyEnforceIf(en)
                else:
                    m.Add(total == k).OnlyEnforceIf(en)
        elif t in ('only', 'avoid'):
            flt = p.get('filter') or {}
            keep = set()
            if t == 'avoid':
                keep = {pid for name in p.get('except_names') or [] for pid in self.g.resolved.get(name, [])}
            if target == 'hotel':
                for k, o in enumerate(self.hotels):
                    hit = labels.matches(self.store, 'hotel', o.poi, flt, resolved=self.g.resolved, room=o.room)
                    unknown = flt.get('area') and labels.unknown(self.store, 'hotel', o.poi, flt, o.room)
                    if (t == 'only' and not hit) or (t == 'avoid' and (hit or unknown) and o.poi.id not in keep):
                        m.Add(self.h[k] == 0).OnlyEnforceIf(en)
                return
            for d, n, lit in self._all_items(target, p.get('scope')):
                e = self._match_expr(target, p.get('filter'), n) if n.kind == ('sight' if target == 'sight' else 'food') else None
                if target == 'meal' and n.kind == 'sight' and lit is not n.present:
                    e = lit if labels.matches_onsite(self.store, n.poi, p.get('filter')) else None
                if t == 'only':
                    if e is None:
                        m.Add(lit == 0).OnlyEnforceIf(en)
                    elif e is not lit:
                        m.Add(lit <= e).OnlyEnforceIf(en)      # zone requirement: package must cover it
                elif n.poi.id not in keep:
                    if flt.get('area') and labels.unknown(self.store, target, n.poi, flt):
                        m.Add(lit == 0).OnlyEnforceIf(en)
                    elif e is not None:
                        m.Add(e == 0).OnlyEnforceIf(en)
        elif t == 'visit':
            ids = set(self.g.resolved.get(p['name'], [])[:1])
            if target == 'hotel':
                lits = [self.h[k] for k, o in enumerate(self.hotels) if o.poi.id in ids]
                if lits:
                    m.Add(sum(lits) >= 1).OnlyEnforceIf(en)
                else:
                    m.AddBoolOr([en.Not()])
                return
            kind = 'sight' if target == 'sight' else 'food'
            nodes = [(d, n) for d, n in self._nodes_of(ids, kind)
                     if (not p.get('day') or d == p['day']) and (not p.get('meal') or n.meal == p['meal'])]
            if not nodes:
                m.AddBoolOr([en.Not()])
                return
            m.Add(sum(n.present for _, n in nodes) >= 1).OnlyEnforceIf(en)
            want, forbid = set(p.get('zones') or []), set(p.get('forbid_zones') or [])
            for _, n in nodes:
                self._time_rules(p, n, en)
                if kind == 'sight' and (want or forbid):
                    good = [lit for lit, o in zip(n.opt, n.options)
                            if want <= set(o.covers or ()) and not forbid & set(o.covers or ())]
                    if good:
                        m.Add(n.present <= sum(good)).OnlyEnforceIf(en)
                    else:
                        m.Add(n.present == 0).OnlyEnforceIf(en)
        elif t == 'timing':
            for d, n, lit in self._all_items(target, p.get('scope')):
                if target == 'meal' and n.kind == 'sight':
                    if labels.matches_onsite(self.store, n.poi, p.get('filter')):
                        m.Add(lit == 0).OnlyEnforceIf(en)  # an on-site meal has no separate scheduled time
                elif self._match_expr(target, p.get('filter'), n) is not None:
                    self._time_rules(p, n, en)
        elif t == 'price_cap' and target == 'meal':
            flt = p.get('filter')
            for _, n, lit in self._all_items('meal', p.get('scope')):
                if n.kind == 'sight':
                    if not labels.matches_onsite(self.store, n.poi, flt):
                        continue
                    value = n.poi.onsite_cost
                elif self._match_expr('meal', flt, n) is None:
                    continue
                else:
                    value = (n.poi.dish_price or n.poi.meal_cost) if p['unit'] == 'dish' else n.poi.meal_cost
                if value is None or value > p['amount']:
                    m.Add(lit == 0).OnlyEnforceIf(en)
        elif t == 'near':
            place = p.get('place')
            if target != 'hotel':
                ids = self.g.resolved.get(place, [])
                ref = self.store.pois[ids[0]] if ids else None
                for _, n, lit in self._all_items(target, p.get('scope')):
                    if target == 'meal' and n.kind == 'sight':
                        if not labels.matches_onsite(self.store, n.poi, p.get('filter')):
                            continue
                        # Constrain this meal only, without prohibiting the visit itself.
                        match = lit
                    else:
                        match = self._match_expr(target, p.get('filter'), n)
                        if match is None:
                            continue
                    point = (n.poi.lat, n.poi.lon)
                    if place == 'hotel' and target == 'meal' and self.hotels:
                        near = [self.h[k] for k, o in enumerate(self.hotels)
                                if travel.haversine_km((o.poi.lat, o.poi.lon), point) <= p['km']]
                        m.Add(sum(near) >= match).OnlyEnforceIf(en)
                    elif ref and travel.haversine_km((ref.lat, ref.lon), point) > p['km']:
                        m.Add(match == 0).OnlyEnforceIf(en)
        elif t == 'order':
            a_ids = set(self.g.resolved.get(p['first'], [])[:1])
            b_ids = set(self.g.resolved.get(p['second'], [])[:1])
            A, B = self._nodes_of(a_ids), self._nodes_of(b_ids)
            # Enabling an order requirement also requires a visit to each endpoint.
            for nodes in (A, B):
                m.AddBoolOr([en.Not(), *(node.present for _, node in nodes)])
            for da, na in A:
                for db, nb in B:
                    if da > db:
                        m.AddBoolOr([na.present.Not(), nb.present.Not(), en.Not()])
                    elif da == db:
                        m.Add(nb.start >= na.start + na.dur).OnlyEnforceIf([na.present, nb.present, en])
        elif t == 'travel_limit':
            if p.get('per_leg_minutes'):
                for d, arcs in self.arcs.items():
                    nodes = self.days[d]
                    for (i, j), lit in arcs.items():
                        if i and j and self.leg(nodes[i].poi, nodes[j].poi)[0] > p['per_leg_minutes']:
                            m.Add(lit == 0).OnlyEnforceIf(en)
                # legs from and back to the hotel count too (the verifier checks them)
                for (d, i, j), sub in self.depot_arcs.items():
                    for _, sl, minutes in sub:
                        if minutes > p['per_leg_minutes']:
                            m.Add(sl == 0).OnlyEnforceIf(en)
            if p.get('per_day_minutes'):
                for d, terms in self.day_travel.items():
                    m.Add(sum(terms) <= p['per_day_minutes']).OnlyEnforceIf(en)
        elif t == 'budget':
            self._budget_reqs = getattr(self, '_budget_reqs', []) + [(r, en)]
        elif t == 'prefer':
            items = self._items(target, p.get('filter'), p.get('scope'))
            if target == 'hotel':
                items = [(None, None, self.h[k]) for k, o in enumerate(self.hotels)
                         if labels.matches(self.store, 'hotel', o.poi, p.get('filter'), resolved=self.g.resolved, room=o.room)]
            self.objective.append(config.W_PREFER_LABEL * r.get('priority', 2) * sum(e for _, _, e in items))
            m.Add(en == 1)
        elif t == 'optimize':
            metric, sign = p.get('metric'), (1 if p.get('direction') == 'maximize' else -1)
            if metric == 'cost':
                self._cost_weight = config.W_COST_PER_1000 * r.get('priority', 2) * 3
            elif metric == 'travel_minutes':
                self.objective.append(sign * config.W_TRAVEL_MINUTE * 2 * sum(self.travel_terms))
            elif metric == 'visits':
                lits = [n.present for nodes in self.days.values() for n in nodes if n.kind == 'sight']
                self.objective.append(sign * 20_000 * sum(lits))
            m.Add(en == 1)
        elif t == 'day_window':
            # leave_after / return_before: in the day bounds of a strict model, enforced here on the wider window
            # (diagnose, relax). leave_before is never a day bound: always enforced here, on days with an activity.
            for d in self.days:
                if p.get('days') and d not in p['days']:
                    continue
                if p.get('leave_after'):
                    m.Add(self.depart[d] >= to_min(p['leave_after'])).OnlyEnforceIf(en)
                if p.get('return_before'):
                    m.Add(self.back[d] <= to_min(p['return_before'])).OnlyEnforceIf(en)
                if p.get('leave_before'):
                    m.Add(self.depart[d] <= to_min(p['leave_before'])).OnlyEnforceIf([en, self.empty[d].Not()])
        # Sight/hotel price caps, hotel_star, hotel_has, near(hotel): filtered in candidates; options kept despite breaking
        # them (relaxed hotel pool, required places) are tied to the guard in build(). meal_slot: in _meal_cover.
        # The guard is not forced here, so diagnose can put the requirement in an unsat core and relax can drop it.

    def _time_rules(self, p, n, en):
        cond = [n.present, en]
        if p.get('start_after'):
            self.m.Add(n.start >= to_min(p['start_after'])).OnlyEnforceIf(cond)
        if p.get('end_before'):
            self.m.Add(n.start + n.dur <= to_min(p['end_before'])).OnlyEnforceIf(cond)
        if p.get('min_minutes'):
            self.m.Add(n.dur >= p['min_minutes']).OnlyEnforceIf(cond)
        if p.get('max_minutes'):
            self.m.Add(n.dur <= p['max_minutes']).OnlyEnforceIf(cond)

    def _budget_terms(self):
        totals = {k: sum(v) if v else 0 for k, v in self.cost.items()}
        totals['total'] = sum(totals.values())
        self.totals = totals
        for r, en in getattr(self, '_budget_reqs', []):
            self.m.Add(totals[r['params']['category']] <= int(r['params']['amount'])).OnlyEnforceIf(en)
        weight = getattr(self, '_cost_weight', 0)
        if weight:                     # minimise cost: thousands of VND keep the objective small
            total = self.m.NewIntVar(0, 10 ** 11, 'cost_total')
            self.m.Add(total == totals['total'])
            scaled = self.m.NewIntVar(0, 10 ** 8, 'cost_k')
            self.m.AddDivisionEquality(scaled, total, 1000)
            self.objective.append(-weight * scaled)

    def _previous_plan(self):
        prev = set(self.previous.get('sights') or [])
        if not prev:
            return
        changes = []
        for nodes in self.days.values():
            for n in nodes:
                if n.kind == 'sight':
                    if n.poi.id in prev:
                        self.m.AddHint(n.present, 1)
                    else:
                        changes.append(n.present)
        present_prev = {}
        for nodes in self.days.values():
            for n in nodes:
                if n.kind == 'sight' and n.poi.id in prev:
                    present_prev.setdefault(n.poi.id, []).append(n.present)
        removed = [1 - sum(lits) for lits in present_prev.values()]
        removed += [1 for pid in prev if pid not in present_prev]
        self.objective.append(-config.W_CHANGE * (sum(changes) + sum(removed)))

    # ------------------------------------------------------------------------------------ solve & extract
    def solve(self, *, workers=None, seed=None, first_solution=False):
        solver = self.cp.CpSolver()
        solver.parameters.max_time_in_seconds = self.seconds
        # Presolve probing on these models can take most of the limit and leave no time for search (status
        # UNKNOWN with no solution, measured on relaxed models with ~10k variables). Probing is off; the rest of
        # presolve stays, capped to two passes.
        solver.parameters.max_presolve_iterations = 2
        solver.parameters.cp_model_probing_level = 0
        if first_solution:
            solver.parameters.stop_after_first_solution = True
        solver.parameters.num_search_workers = workers or config.SOLVER_WORKERS
        solver.parameters.random_seed = config.SOLVER_SEED if seed is None else seed
        started = time.monotonic()
        status = solver.Solve(self.m)
        self.status = solver.StatusName(status)
        self.wall = time.monotonic() - started
        self.solver = solver
        return self.status in ('OPTIMAL', 'FEASIBLE')

    def unsat_core(self):
        """Ids of hard requirements that together make the problem infeasible (diagnose mode only)."""
        lits = {r['id']: self.guards[r['id']] for r in self.g.hard() if r['id'] in self.guards}
        self.m.AddAssumptions(list(lits.values()))
        solver = self.cp.CpSolver()
        solver.parameters.max_time_in_seconds = max(5.0, self.seconds / 2)
        solver.parameters.num_search_workers = 1
        status = solver.Solve(self.m)
        if solver.StatusName(status) != 'INFEASIBLE':
            return []
        core = set(solver.SufficientAssumptionsForInfeasibility())
        return [rid for rid, lit in lits.items() if lit.Index() in core]

    def extract(self):
        v, b = self.solver.Value, self.solver.BooleanValue
        hotel = None
        if self.hotels:
            hotel = next(o for k, o in enumerate(self.hotels) if b(self.h[k]))
        days = []
        for day in self.g.days:
            nodes, arcs = self.days[day.index], self.arcs[day.index]
            succ = {i: j for (i, j), lit in arcs.items() if b(lit)}
            order, cur = [], succ.get(0)
            while cur not in (None, 0) and len(order) < len(nodes):
                order.append(cur)
                cur = succ.get(cur)
            events, prev, now = [], None, v(self.depart[day.index])
            for idx in order:
                n = nodes[idx]
                if prev is None:
                    k = next((k for k, o in enumerate(self.hotels) if b(self.h[k])), 0)
                    minutes, km = self._depot_leg(k, n) if self.hotels else (0, 0.0)
                else:
                    minutes, km = self.leg(prev.poi, n.poi)
                arrival = now + minutes
                start, dur = v(n.start), v(n.dur)
                ev = {'kind': n.kind if n.kind == 'sight' else n.meal, 'poi_id': n.poi.id, 'name': n.poi.name,
                      'arrival': arrival, 'start': start, 'end': start + dur, 'duration': dur,
                      'travel_minutes': minutes, 'travel_km': km, 'fare_vnd': travel.fare(km, self.g.travelers) if km else 0,
                      'wait_minutes': max(0, start - arrival - n.access)}
                if n.kind == 'sight':
                    o = next(o for lit, o in zip(n.opt, n.options) if b(lit))
                    ev.update(ticket_variant=o.variant, ticket_covers=o.covers, cost_vnd=o.total_vnd,
                              max_person_vnd=o.max_person_vnd,
                              estimate=o.estimate, quality=n.poi.quality,
                              onsite_meals=[meal for meal, lit in n.onsite.items() if b(lit)])
                    ev['onsite_cost_vnd'] = int(round((n.poi.onsite_cost or 0) * self.g.travelers)) * len(ev['onsite_meals'])
                else:
                    ev.update(cost_vnd=int(round((n.poi.meal_cost or 0) * self.g.travelers)), dish_tags=n.poi.dish_tags,
                              quality=n.poi.quality)
                events.append(ev)
                prev, now = n, start + dur
            back_minutes, back_km = (0, 0.0)
            if prev is not None and self.hotels:
                k = next(k for k, o in enumerate(self.hotels) if b(self.h[k]))
                back_minutes, back_km = self._depot_leg(k, prev, to_node=False)
            days.append({'day': day.index, 'weekday': day.weekday, 'leave': v(self.depart[day.index]),
                         'return': now + back_minutes, 'return_travel_minutes': back_minutes,
                         'return_fare_vnd': travel.fare(back_km, self.g.travelers) if back_km else 0,
                         'events': events,
                         'missing_meals': [meal for d, meal, lit in self.missing_meal if d == day.index and b(lit)]})
        costs = {'hotel': hotel.cost_vnd if hotel else 0,
                 'tickets': sum(e['cost_vnd'] for d in days for e in d['events'] if e['kind'] == 'sight'),
                 'food': sum(e['cost_vnd'] for d in days for e in d['events'] if e['kind'] != 'sight')
                 + sum(e.get('onsite_cost_vnd', 0) for d in days for e in d['events']),
                 'transport': sum(e['fare_vnd'] for d in days for e in d['events']) + sum(d['return_fare_vnd'] for d in days)}
        costs['total'] = sum(costs.values())
        return {'status': self.status, 'solver_seconds': round(self.wall, 2), 'objective': self.solver.ObjectiveValue(),
                'hotel': None if not hotel else {'poi_id': hotel.poi.id, 'name': hotel.poi.name, 'rooms': hotel.rooms,
                                                 'nights': hotel.nights, 'room': hotel.room, 'cost_vnd': hotel.cost_vnd,
                                                 'star': hotel.poi.star, 'estimate': hotel.estimate},
                'days': days, 'costs': costs,
                'violated': [rid for rid, lit in self.guards.items() if not b(lit)]}


def conflict_set(store, g, cands, *, previous=None, seconds=None):
    """A minimal set of hard requirements that cannot hold together (deletion filter).

    Starts from the CP-SAT assumption core when it is available, then drops requirements one by one: a requirement
    leaves the set when the strict model without it is still proven INFEASIBLE. Each check is a strict model (small,
    the day windows prune most nodes) stopped at its first solution. A check that times out keeps the requirement,
    so the answer may be larger than minimal but never names a requirement that is not involved."""
    hard = [r['id'] for r in g.hard() if r['template'] != 'custom']
    budget = max(3.0, (seconds or config.SOLVER_SECONDS) / 4)

    def status(enforced):
        m = TripModel(store, g, cands, mode='strict', previous=previous, seconds=budget,
                      relaxed_ids=set(hard) - set(enforced))
        m.build()
        m.solve(first_solution=True)
        return m.status

    core = list(hard)
    diag = TripModel(store, g, cands, mode='diagnose', previous=previous, seconds=budget)
    diag.build()
    seed = [rid for rid in diag.unsat_core() if rid in hard]
    if seed and status(seed) == 'INFEASIBLE':
        core = [rid for rid in hard if rid in seed]
    for rid in list(core):
        trial = [x for x in core if x != rid]
        if status(trial) == 'INFEASIBLE':
            core = trial
    return core


def plan_cut(plan):
    return {'nodes': {(d['day'], e['poi_id']) for d in plan['days'] for e in d['events']},
            'hotel': (plan.get('hotel') or {}).get('poi_id')}


def solve_trip(store, g, cands, *, previous=None, alternatives=None, seconds=None):
    """Strict solve; on infeasibility explain with an unsat core and return a best-effort relaxed plan.
    Free-DSL (custom) requirements are checked on the plan; a failing plan is cut off and the model re-solved."""
    from travel_agent.planning import custom_dsl
    out = {'plan': None, 'alternatives': [], 'conflict_ids': [], 'mode': 'strict', 'custom_rounds': 0}
    strict = TripModel(store, g, cands, mode='strict', previous=previous, seconds=seconds)
    strict.build()
    solved = strict.solve()
    out['solver_runs'] = [{'mode': 'strict', 'status': strict.status, 'seconds': round(strict.wall, 2)}]
    if strict.status == 'UNKNOWN' and config.STRICT_RETRY_FACTOR > 0:
        # Time ran out before a first feasible plan or a proof of infeasibility. Latency is acceptable for the
        # product, so search longer before giving up and relaxing hard requirements.
        strict = TripModel(store, g, cands, mode='strict', previous=previous,
                           seconds=(seconds or config.SOLVER_SECONDS) * config.STRICT_RETRY_FACTOR)
        strict.build()
        solved = strict.solve()
        out['solver_runs'].append({'mode': 'strict_retry', 'status': strict.status, 'seconds': round(strict.wall, 2)})
    if solved:
        out['plan'] = strict.extract()
        has_custom = any(r['template'] == 'custom' for r in g.requirements)
        failed = custom_dsl.failing(store, g, out['plan']) if has_custom else []
        best, best_failed, cuts = out['plan'], failed, []
        while failed and out['custom_rounds'] < config.CUSTOM_RESOLVE_ROUNDS:
            cuts.append(plan_cut(out['plan']))
            out['custom_rounds'] += 1
            retry = TripModel(store, g, cands, mode='strict', previous=previous, cuts=cuts, seconds=seconds)
            retry.build()
            if not retry.solve():
                break
            out['plan'] = retry.extract()
            failed = custom_dsl.failing(store, g, out['plan'])
            if len(failed) < len(best_failed):
                best, best_failed = out['plan'], failed
        out['plan'], out['custom_failed'] = best, best_failed
    else:
        # Only a proven INFEASIBLE strict model is a conflict; UNKNOWN means the time limit ran out.
        if strict.status == 'INFEASIBLE':
            started = time.monotonic()
            out['conflict_ids'] = conflict_set(store, g, cands, previous=previous, seconds=seconds)
            out['solver_runs'].append({'mode': 'conflict_set', 'status': 'done',
                                       'seconds': round(time.monotonic() - started, 2)})
        relax = TripModel(store, g, cands, mode='relax', previous=previous, seconds=seconds)
        relax.build()
        relaxed = relax.solve()
        out['solver_runs'].append({'mode': 'relax', 'status': relax.status, 'seconds': round(relax.wall, 2)})
        if relaxed:
            out['plan'] = relax.extract()
            out['mode'] = 'relaxed'
        return out
    used = {e['poi_id'] for d in out['plan']['days'] for e in d['events'] if e['kind'] == 'sight'}
    for _ in range(config.ALTERNATIVES if alternatives is None else alternatives):
        alt = TripModel(store, g, cands, mode='strict', previous=previous, exclude_sets=[used],
                        seconds=max(4.0, (seconds or config.SOLVER_SECONDS) / 3))
        alt.build()
        if alt.solve():
            out['alternatives'].append(alt.extract())
    return out
