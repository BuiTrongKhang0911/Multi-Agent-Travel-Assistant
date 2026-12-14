"""Two-valued DSL_Evaluator: tree-walking interpreter over the validated IR (never eval/exec).
A missing value makes its comparison false; evidence names the missing field."""
from __future__ import annotations

from travel_agent.poi_identity import poi_identity

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

from .classify import split_conjuncts
from .ir import (Assign, AugAssign, BinOp, BoolOp, Call, Cmp, Const, For, If, IfExpr, Name, Neg, Not,
                 Program, Return)
from .parse import parse_expr
from .printer import print_expr

STEP_BUDGET = 200_000
MEAL_KINDS = ('breakfast', 'lunch', 'dinner')


@dataclass(frozen=True)
class Missing:
    field: str


@dataclass(frozen=True)
class Undefined:
    reason: str


class StepBudgetExceeded(Exception):
    pass


@dataclass
class Element:
    kind: str                 # sightseeing | meals | hotel | place
    identity: str
    alias: str | None
    row: dict
    event: dict | None = None
    day: int | None = None

    @property
    def poi(self):
        return self.row.get('poi') or {}


@dataclass
class DayView:
    index: int
    weekday: str
    plan: dict


@dataclass
class NameRef:
    element: Element


@dataclass
class Trace:
    missing: list = field(default_factory=list)
    forced_fail: list = field(default_factory=list)
    elements: list = field(default_factory=list)
    steps: int = 0


def _minutes(clock):
    h, m = clock.split(':')
    return int(h) * 60 + int(m)


def _clock(value):
    value = math.ceil(value - 1e-9)
    return f'{value // 60:02d}:{value % 60:02d}'


def _norm(text):
    from .textnorm import normalize_name
    return normalize_name(text)


def _rating(poi):
    best = None
    for r in poi.get('rating') or []:
        score, scale, count = r.get('score'), r.get('scale'), r.get('review_count') or 0
        if type(score) in (int, float) and type(scale) in (int, float) and scale > 0:
            if best is None or count > best[1]:
                best = (score / scale * 5, count)
    return best[0] if best else None


class ArtifactContext:
    """Reads output.json (final schedule), candidates.json and coordinator.json."""

    def __init__(self, output, pools, coordinator, *, rows):
        """rows: alias -> {'poi', 'label_decisions', prices}, built by the caller (custom_dsl._context)."""
        self.output, self.pools, self.coordinator = output, pools, coordinator
        self.trip = coordinator['trip']
        self.rows = rows
        self._collections = {'sightseeing': [], 'meals': [], 'hotel': []}
        self._days = []
        for day in output.get('days') or []:
            index = day['day_index']
            self._days.append(DayView(index, day.get('weekday'), day))
            for event in day.get('schedule') or []:
                row = self.rows.get(event['poi_id'], {})
                pid = (poi_identity(row.get('poi') or {}) or event['poi_id'])
                if event['kind'] == 'sightseeing':
                    self._collections['sightseeing'].append(Element('sightseeing', pid, event['poi_id'], row, event, index))
                elif event['kind'] in MEAL_KINDS:
                    self._collections['meals'].append(Element('meals', f"{index}:{event['kind']}:{event['poi_id']}",
                                                              event['poi_id'], row, event, index))
            for s in day.get('hotel_meal_suggestions') or []:
                row = self.rows.get(s['poi_id'], {})
                self._collections['meals'].append(Element('meals', f"{index}:{s['meal']}:{s['poi_id']}", s['poi_id'],
                                                          row, {**s, 'kind': s['meal'], 'suggestion': True}, index))
        hotel = (pools.get('hotel') or {}).get('hotel')
        if hotel:
            self._collections['hotel'].append(Element('hotel', poi_identity(hotel['poi']), 'hotel', hotel))

    def collection(self, kind):
        return list(self._collections[kind])

    def days(self):
        return list(self._days)

    def place(self, name):
        resolved = (self.pools.get('place_resolutions') or {}).get(name)
        if not resolved or 'poi' not in resolved:
            return Missing(f'place({name})')
        return Element('place', poi_identity(resolved['poi']), None, {'poi': resolved['poi']})

    def travelers(self):
        return self.trip['travelers']

    def cost(self, kind):
        o, t = self.output, self.trip['travelers']
        if kind == 'total':
            return o.get('total_cost_vnd', Missing('output.total_cost_vnd'))
        if kind == 'hotel':
            return o.get('lodging_estimate_vnd', Missing('output.lodging_estimate_vnd'))
        if kind == 'transport':
            return o.get('transport_cost_vnd', 0)
        if kind == 'tickets':
            return sum((e.row.get('default_price_vnd') or 0) * t for e in self._collections['sightseeing'])
        if kind == 'food':
            total = 0
            for day in o.get('days') or []:
                total += sum((self.rows.get(e['poi_id'], {}).get('reference_price_vnd') or 0) * t
                             for e in day.get('schedule') or [] if e['kind'] in MEAL_KINDS)
                total += day.get('onsite_meal_estimate_vnd', 0) + day.get('hotel_meals_cost_vnd', 0)
            return total
        return Missing(f'cost({kind})')

    def variables(self):
        n = self.trip['time']['number_of_days']
        return {'travelers': self.trip['travelers'], 'n_days': n, 'n_nights': max(0, n - 1)}

    def day_start(self, view):
        plan = view.plan
        if 'hotel_departure_minutes' in plan:
            return _clock(plan['hotel_departure_minutes'])
        if plan.get('hotel_departure_time'):
            return plan['hotel_departure_time']
        return Missing(f'leave_time(day {view.index})')

    def name_match(self, element, name):
        resolved_names = self.coordinator.get('place_results')
        if resolved_names is not None:
            return any(r['kind'] == element.kind and r['status'] == 'resolved'
                       and _norm(r['query']) == _norm(name)
                       and r['poi_id'] == poi_identity(element.poi) for r in resolved_names.values())
        resolutions = (self.pools.get('sightseeing') or {}).get('must_visit_resolutions') or []
        for r in resolutions:
            if _norm(r.get('query', '')) == _norm(name) and r.get('poi_id') == poi_identity(element.poi):
                return True
        for r in (self.pools.get('place_resolutions') or {}).items():
            key, value = r
            if _norm(key) == _norm(name) and value.get('poi_id') == poi_identity(element.poi):
                return True
        canonical = _norm(element.poi.get('canonical_name') or '')
        target = _norm(name)
        if not target:
            return False
        return canonical == target or f' {target} ' in f' {canonical} '


class _Return(Exception):
    def __init__(self, value):
        self.value = value


class Interpreter:
    def __init__(self, ctx, step_budget=STEP_BUDGET):
        self.ctx, self.budget, self.trace = ctx, step_budget, Trace()

    def step(self):
        self.trace.steps += 1
        if self.trace.steps > self.budget:
            raise StepBudgetExceeded()

    def missing(self, value):
        if isinstance(value, Missing) and value.field not in self.trace.missing:
            self.trace.missing.append(value.field)
        if isinstance(value, Undefined) and value.reason not in self.trace.forced_fail:
            self.trace.forced_fail.append(value.reason)

    def use(self, element):
        label = element.alias or element.identity
        if label not in self.trace.elements:
            self.trace.elements.append(label)

    # ------------------------------------------------------------- expressions
    def ev(self, node, env):
        self.step()
        if isinstance(node, Const):
            return node.value
        if isinstance(node, Name):
            if node.id in ('sightseeing', 'meals', 'hotel'):
                return self.ctx.collection(node.id)
            if node.id == 'days':
                return self.ctx.days()
            if node.id in env:
                return env[node.id]
            variables = self.ctx.variables()
            if node.id in variables:
                return variables[node.id]
            raise KeyError(node.id)
        if isinstance(node, BoolOp):
            values = [self.truth(self.ev(v, env)) for v in node.values]   # no short circuit
            return all(values) if node.op == 'and' else any(values)
        if isinstance(node, Not):
            return not self.truth(self.ev(node.operand, env))
        if isinstance(node, Neg):
            v = self.ev(node.operand, env)
            return v if isinstance(v, (Missing, Undefined)) else -v
        if isinstance(node, BinOp):
            return self.arith(node.op, self.ev(node.left, env), self.ev(node.right, env))
        if isinstance(node, IfExpr):
            return self.ev(node.body, env) if self.truth(self.ev(node.test, env)) else self.ev(node.orelse, env)
        if isinstance(node, Cmp):
            return self.compare(node, env)
        if isinstance(node, Call):
            return self.call(node, env)
        raise TypeError(type(node).__name__)

    def truth(self, value):
        if isinstance(value, (Missing, Undefined)):
            self.missing(value)
            return False
        return bool(value)

    def arith(self, op, a, b):
        for v in (a, b):
            if isinstance(v, Undefined):
                return v
        for v in (a, b):
            if isinstance(v, Missing):
                return v
        if op == '+':
            return a + b
        if op == '-':
            return a - b
        if op == '*':
            return a * b
        if b == 0:
            u = Undefined('chia cho 0')
            self.missing(u)
            return u
        return a / b

    def compare(self, node, env):
        a, b = self.ev(node.left, env), self.ev(node.right, env)
        for v in (a, b):
            if isinstance(v, (Missing, Undefined)):
                self.missing(v)
                return False
        if isinstance(a, NameRef) or isinstance(b, NameRef):
            ref, text = (a, b) if isinstance(a, NameRef) else (b, a)
            hit = self.ctx.name_match(ref.element, text)
            return hit if node.op == '==' else not hit
        if isinstance(a, str) and isinstance(b, str) and ':' in a and ':' in b:
            a, b = _minutes(a), _minutes(b)
        return {'==': a == b, '!=': a != b, '<': a < b, '<=': a <= b, '>': a > b, '>=': a >= b}[node.op]

    def day_view(self, value):
        if isinstance(value, DayView):
            return value
        for view in self.ctx.days():
            if view.index == value:
                return view
        return Missing(f'ngày {value}')

    def bound(self, node, env):
        kind = None
        coll = self.ev(node.args[0], env)
        return coll

    def each(self, items, var, cond, env):
        out = []
        for item in items:
            self.step()
            inner = {**env, var: item}
            out.append((item, self.ev(cond, inner)))
        return out

    def call(self, c, env):
        n, args = c.name, c.args
        if n in ('count', 'exists', 'all', 'sum', 'min', 'max', 'one', 'filter'):
            items = self.ev(args[0], env)
            var = 'd' if items and isinstance(items[0], DayView) or (isinstance(args[0], Name) and args[0].id == 'days') else 'x'
            if n == 'count' and len(args) == 1:
                for item in items:
                    if isinstance(item, Element):
                        self.use(item)
                return len(items)
            pairs = self.each(items, var, args[1], env)
            if n in ('count', 'exists', 'all', 'filter', 'one'):
                hits = [item for item, v in pairs if self.truth(v)]
                for item in hits:
                    if isinstance(item, Element):
                        self.use(item)
                if n == 'count':
                    return len(hits)
                if n == 'exists':
                    return bool(hits)
                if n == 'all':
                    return len(hits) == len(pairs)
                if n == 'filter':
                    return hits
                if len(hits) != 1:
                    self.trace.forced_fail.append(f'one(...) khớp {len(hits)} phần tử')
                    return Missing(f'one: khớp {len(hits)} phần tử')
                return hits[0]
            values = [v for _, v in pairs]
            for v in values:
                if isinstance(v, (Missing, Undefined)):
                    self.missing(v)
                    return v
            if n == 'sum':
                return sum(values)
            if not values:
                return Missing(f'{n} trên tập rỗng')
            return min(values) if n == 'min' else max(values)
        if n == 'day':
            items = self.ev(args[0], env)
            view = self.day_view(self.ev(args[1], env))
            if isinstance(view, Missing):
                self.missing(view)
                return []
            return [e for e in items if e.day == view.index]
        if n in ('union', 'inter', 'diff'):
            a, b = self.ev(args[0], env), self.ev(args[1], env)
            key = (lambda e: e.index) if (a and isinstance(a[0], DayView)) or (b and isinstance(b[0], DayView)) else (lambda e: e.identity)
            kb = {key(e) for e in b}
            if n == 'union':
                ka = {key(e) for e in a}
                return list(a) + [e for e in b if key(e) not in ka]
            if n == 'inter':
                return [e for e in a if key(e) in kb]
            return [e for e in a if key(e) not in kb]
        if n == 'place':
            return self.ctx.place(args[0].value)
        if n == 'cost':
            return self.ctx.cost(args[0].value)
        if n in ('weekday', 'leave_time', 'return_time', 'travel_minutes'):
            view = self.day_view(self.ev(args[0], env))
            if isinstance(view, Missing):
                return view
            plan = view.plan
            if n == 'weekday':
                return view.weekday
            if n == 'leave_time':
                return self.ctx.day_start(view)
            if n == 'return_time':
                return plan.get('final_hotel_return_time') or plan.get('hotel_return_time') or Missing(f'giờ về ngày {view.index}')
            return sum(e.get('travel_minutes', 0) for e in plan.get('schedule') or []) + plan.get('return_minutes', 0)
        if n == 'dist_km':
            a, b = self.ev(args[0], env), self.ev(args[1], env)
            for v in (a, b):
                if isinstance(v, Missing):
                    return v
            return self.haversine(a, b)
        if n in ('maximize', 'minimize'):
            return self.ev(args[0], env)
        element = self.ev(args[0], env)
        if isinstance(element, Missing):
            return element
        self.use(element)
        return self.element_fn(n, element, args, env)

    def element_fn(self, n, e, args, env):
        if n == 'label':
            q = args[1].value
            decision = (e.row.get('label_decisions') or {}).get(q)
            if decision is None:
                return Missing(f'chưa gán nhãn {q!r} cho {e.alias or e.identity}')
            return bool(decision['value'])
        if n == 'name':
            return NameRef(e)
        if n == 'price':
            if e.kind == 'sightseeing':
                v = e.row.get('default_price_vnd')
                return v if v is not None else Missing(f'price({e.alias}): default_price_vnd')
            if e.kind == 'meals':
                v = e.row.get('reference_price_vnd')
                return v if v is not None else Missing(f'price({e.alias}): reference_price_vnd')
            room = e.row.get('selected_room') or {}
            return room.get('cost', Missing('price(hotel): selected_room.cost'))
        if n == 'rating':
            v = _rating(e.poi)
            return v if v is not None else Missing(f'rating({e.alias or e.identity})')
        if n == 'star':
            v = (e.poi.get('star_rating') or {}).get('value')
            return v if type(v) is int else Missing('star(hotel): star_rating')
        if n == 'rooms':
            return e.row.get('room_count', Missing('rooms(hotel): room_count'))
        if n == 'meal':
            return e.event.get('kind')
        if n in ('start', 'end'):
            if e.event.get('suggestion'):
                return Missing(f'{n}({e.alias}): bữa gợi ý ngoài tuyến không có giờ cố định')
            if f'{n}_minutes' in e.event:
                return _clock(e.event[f'{n}_minutes'])
            return e.event.get(n, Missing(f'{n}({e.alias})'))
        if n == 'duration':
            return e.event.get('duration_minutes', Missing(f'duration({e.alias})'))
        if n == 'travel_to':
            return e.event.get('travel_minutes', Missing(f'travel_to({e.alias})'))
        if n == 'day_of':
            return e.day
        raise KeyError(n)

    @staticmethod
    def haversine(a, b):
        lat1, lon1, lat2, lon2 = a.poi.get('latitude'), a.poi.get('longitude'), b.poi.get('latitude'), b.poi.get('longitude')
        if None in (lat1, lon1, lat2, lon2):
            return Missing('tọa độ')
        p1, p2 = math.radians(lat1), math.radians(lat2)
        dl, dp = math.radians(lon2 - lon1), p2 - p1
        h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
        return 6371.0088 * 2 * math.asin(math.sqrt(max(0, min(1, h))))

    # ---------------------------------------------------------------- programs
    def run(self, node):
        if isinstance(node, Program):
            try:
                self.block(node.body, {})
            except _Return as r:
                return r.value
            raise RuntimeError('program ended without return')
        return self.ev(node, {})

    def block(self, body, env):
        for st in body:
            self.step()
            if isinstance(st, Assign):
                env[st.target] = self.ev(st.value, env)
            elif isinstance(st, AugAssign):
                env[st.target] = self.arith(st.op, env[st.target], self.ev(st.value, env))
            elif isinstance(st, For):
                items = self.ev(st.iter, env)
                for item in items:
                    self.step()
                    env[st.target] = item
                    self.block(st.body, env)
                env.pop(st.target, None)
            elif isinstance(st, If):
                for test, branch in st.branches:
                    if self.truth(self.ev(test, env)):
                        self.block(branch, env)
                        break
                else:
                    self.block(st.orelse, env)
            elif isinstance(st, Return):
                raise _Return(self.ev(st.value, env))


def evaluate_constraint(node, ctx, *, step_budget=STEP_BUDGET):
    it = Interpreter(ctx, step_budget)
    try:
        value = it.run(node)
    except StepBudgetExceeded:
        it.trace.forced_fail.append('vượt giới hạn bước')
        return False, it.trace, None
    ok = it.truth(value) and not it.trace.forced_fail
    return ok, it.trace, value


def evaluate_number(node, ctx, *, step_budget=STEP_BUDGET):
    it = Interpreter(ctx, step_budget)
    try:
        value = it.run(node)
    except StepBudgetExceeded:
        return Undefined('vượt giới hạn bước'), it.trace
    if isinstance(value, (Missing, Undefined)):
        it.missing(value)
    return value, it.trace


def _jsonable(value):
    if isinstance(value, (Missing, Undefined)):
        return None
    if isinstance(value, (bool, int, float, str)) or value is None:
        return value
    if isinstance(value, list):
        return len(value)
    return str(value)


def evaluate_plan(coordinator, ctx):
    constraints, by_id = [], {}
    for item in coordinator.get('constraint_plan', []):
        by_id.setdefault(item['id'], []).append(item)
    for cid, parts in by_id.items():
        part_results = []
        for item in parts:
            node = parse_expr(item['expr'], role='constraint')
            ok, trace, value = evaluate_constraint(node, ctx)
            part_results.append({'part': item['part'], 'expr': item['expr'], 'render': item.get('render'),
                                 'shape': item.get('shape'), 'pass': ok, 'value': _jsonable(value),
                                 'elements': trace.elements, 'missing': trace.missing,
                                 'forced_fail': trace.forced_fail})
        passed = all(p['pass'] for p in part_results)
        constraints.append({'id': cid, 'status': 'pass' if passed else 'fail', 'score': int(passed),
                            'parts': part_results})
    preferences = []
    for item in coordinator.get('preference_plan', []):
        node = parse_expr(item['expr'], role='preference')
        value, trace = evaluate_number(node, ctx)
        entry = {'id': item['id'], 'expr': item['expr'], 'render': item.get('render'), 'targets': item.get('targets'),
                 'value': None if isinstance(value, (Missing, Undefined)) else value, 'elements': trace.elements,
                 'missing': trace.missing}
        if isinstance(value, Undefined):
            entry['note'] = f'không tính được ({value.reason})'
        preferences.append(entry)
    total = len(constraints)
    return {'version': 1, 'source': 'output.json', 'constraints': constraints,
            'score': {'passed': sum(c['score'] for c in constraints), 'total': total},
            'preferences': preferences}
