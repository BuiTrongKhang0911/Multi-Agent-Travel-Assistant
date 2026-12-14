"""Escape hatch for requirements that no typed template can express.

A requirement with template "custom" carries params.expr written in the ChinaTravel-style DSL of
planning/dsl (safe AST interpreter, never eval/exec). Custom requirements are NOT compiled into the
solver. After a plan is found they are evaluated on it; when one fails, the pipeline forbids that exact plan
and solves again (at most config.CUSTOM_RESOLVE_ROUNDS times).

Labels inside label(x, 'q') may be a sightseeing tag, a dish tag/group, a hotel tag, or any Vietnamese
synonym of those (resolved through the knowledge base synonyms).
"""
from __future__ import annotations

from travel_agent.planning.dsl.evaluate import ArtifactContext, evaluate_constraint
from travel_agent.planning.dsl.parse import parse_expr
from travel_agent.planning.dsl.typecheck import TypeContext, typecheck
from travel_agent.shared.labels import tagging as labels
from travel_agent.planning.text import norm, to_clock


def check(expr, n_days=None):
    """Error message or None. Parses and type-checks with the DSL registry."""
    try:
        typecheck(parse_expr(expr, role='constraint'), TypeContext(number_of_days=n_days), role='constraint')
    except Exception as exc:          # DslError and SyntaxError carry readable messages
        return f'{type(exc).__name__}: {str(exc)[:200]}'
    return None


class _Labels(dict):
    """label_decisions computed on demand from the v2 knowledge base."""

    def __init__(self, store, target, poi, room=None, onsite_dishes=None):
        super().__init__()
        self.store, self.target, self.poi, self.room, self.onsite = store, target, poi, room, onsite_dishes

    def get(self, q, default=None):
        hit = self.store.synonyms().get(norm(q))
        if hit is None:
            key = q.strip()
            kind = ('dish_group' if key in self.store.dish_groups else 'dish' if key in self.store.dish_tags
                    else 'hotel' if key in self.store.hotel_tags else 'sight')
            hit = (kind, key)
        kind, key = hit
        if self.onsite is not None:           # on-site meal: only its own dish tags count
            value = bool(self.store.dishes_in(key) & set(self.onsite)) if kind in ('dish', 'dish_group') else False
        elif kind in ('dish', 'dish_group'):
            value = labels.matches(self.store, 'meal', self.poi, {'dishes': [key]})
        elif kind == 'hotel':
            value = labels.hotel_tag_ok(self.store, self.poi, key, self.room)
        else:
            value = self.poi.labels.get(key) == 'D'
        return {'value': value}


def _context(store, g, plan):
    rows, days = {}, []
    for d in plan['days']:
        schedule, suggestions = [], []
        for i, e in enumerate(d['events']):
            poi = store.pois[e['poi_id']]
            alias = f'{e["kind"]}:{d["day"]}:{i}'
            if e['kind'] == 'sight':
                rows[alias] = {'poi': poi.raw, 'label_decisions': _Labels(store, 'sight', poi),
                               'default_price_vnd': e['cost_vnd'] / max(1, g.travelers)}
                kind = 'sightseeing'
            else:
                rows[alias] = {'poi': poi.raw, 'label_decisions': _Labels(store, 'meal', poi),
                               'reference_price_vnd': poi.meal_cost}
                kind = e['kind']
            schedule.append({'poi_id': alias, 'kind': kind, 'start_minutes': e['start'], 'end_minutes': e['end'],
                             'duration_minutes': e['duration'], 'travel_minutes': e['travel_minutes']})
            for meal in e.get('onsite_meals') or []:   # on-site meals count as meals of that day
                oalias = f'onsite:{d["day"]}:{meal}'
                rows[oalias] = {'poi': poi.raw, 'reference_price_vnd': poi.onsite_cost,
                                'label_decisions': _Labels(store, 'meal', poi, onsite_dishes=(
                                    poi.raw.get('onsite_dining') or {}).get('dish_tags') or [])}
                suggestions.append({'poi_id': oalias, 'meal': meal})
        days.append({'day_index': d['day'], 'weekday': d['weekday'], 'schedule': schedule,
                     'hotel_meal_suggestions': suggestions, 'hotel_meals_cost_vnd': 0,
                     'hotel_departure_minutes': d['leave'], 'final_hotel_return_time': to_clock(d['return']),
                     'return_minutes': d['return_travel_minutes'],
                     'onsite_meal_estimate_vnd': sum(e.get('onsite_cost_vnd', 0) for e in d['events'])})
    hotel = None
    if plan.get('hotel'):
        h = plan['hotel']
        poi = store.pois[h['poi_id']]
        hotel = {'poi': poi.raw, 'selected_room': {'cost': h['room'].get('amount')}, 'room_count': h['rooms'],
                 'label_decisions': _Labels(store, 'hotel', poi, room=h['room'])}
    c = plan['costs']
    output = {'days': days, 'total_cost_vnd': c['total'], 'lodging_estimate_vnd': c['hotel'],
              'transport_cost_vnd': c['transport']}
    names = {name: {'query': name, 'kind': kind, 'status': 'resolved', 'poi_id': ids[0]}
             for name, ids in g.resolved.items() if ids
             for kind in ('sightseeing', 'meals', 'hotel', 'place')}
    coordinator = {'trip': {'travelers': g.travelers, 'time': {'number_of_days': len(g.days)}},
                   'place_results': {f'{k}:{v["kind"]}': v for k, v in names.items()} or None}
    pools = {'hotel': {'hotel': hotel}, 'place_resolutions': {
        name: {'poi': {'_id': ids[0], 'latitude': store.pois[ids[0]].lat,
                       'longitude': store.pois[ids[0]].lon}} for name, ids in g.resolved.items() if ids}}
    return ArtifactContext(output, pools, coordinator, rows=rows)


def evaluate(store, g, plan, requirement):
    """{'status': 'pass'|'fail', 'evidence': str} for one custom requirement on one plan."""
    node = parse_expr(requirement['params']['expr'], role='constraint')
    ok, trace, value = evaluate_constraint(node, _context(store, g, plan))
    evidence = '; '.join(m for m in (trace.missing + trace.forced_fail)[:3])
    if ok:
        return {'status': 'pass', 'evidence': f'biểu thức đúng ({value})' if not isinstance(value, bool) else 'biểu thức đúng'}
    status = 'unverified' if trace.missing and not trace.forced_fail else 'fail'
    return {'status': status, 'evidence': evidence or 'biểu thức sai trên lịch này'}


def failing(store, g, plan):
    return [r['id'] for r in g.requirements if r['template'] == 'custom'
            and evaluate(store, g, plan, r)['status'] == 'fail']
