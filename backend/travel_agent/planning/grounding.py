"""Bind a validated spec to the knowledge base: trip days, people, resolved names and new tags, plus the
support of every requirement (how many POIs can satisfy it and how well the data can verify it)."""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field

from travel_agent.planning import config
from travel_agent.planning.kb import areas
from travel_agent.shared.labels import tagging as labels
from travel_agent.planning.spec.model import party_people, travelers
from travel_agent.planning.text import fold, norm, to_min

ROLE = labels.ROLE_OF_TARGET


@dataclass
class Day:
    index: int            # 1-based
    weekday: str
    start: int            # minutes, after day_window requirements
    end: int
    meals: list           # meal kinds that must be served this day (environment meals + meal_slot requirements)
    base_start: int | None = None   # window without day_window requirements (the solver may relax them)
    base_end: int | None = None
    env_meals: list | None = None   # meals required by the window alone, without meal_slot requirements
    base_meals: list | None = None      # meals of the wide window (meal_slot included)
    base_env_meals: list | None = None  # meals required by the wide window alone


@dataclass
class Grounded:
    spec: dict
    days: list
    people: list
    travelers: int
    resolved: dict = field(default_factory=dict)      # name -> [poi ids]
    unresolved: list = field(default_factory=list)    # names with no match
    ambiguous: dict = field(default_factory=dict)     # name -> [(id, name)] when several distinct places match
    support: dict = field(default_factory=dict)       # requirement id -> info
    notes: list = field(default_factory=list)
    areas: dict = field(default_factory=dict)         # requirement id -> polygon or clarification metadata
    locked_requirements: set[str] = field(default_factory=set)

    @property
    def requirements(self):
        return self.spec['requirements']

    def hard(self):
        return [r for r in self.requirements if r['kind'] == 'hard']


def _day_windows(core, reqs, *, defaults_as_bounds=True):
    """Build daily windows, optionally using defaults only for unspecified bounds."""
    n = core['days']
    start_index = config.WEEKDAYS.index(core['start_weekday'])
    base_start = to_min(core.get('day_start'))
    base_end = to_min(core.get('day_end'))
    if defaults_as_bounds:
        base_start = base_start or config.DEFAULT_DAY_START
        base_end = base_end or config.DEFAULT_DAY_END
    days = []
    for i in range(n):
        s, e = base_start, base_end
        for r in reqs:
            if r['template'] != 'day_window':
                continue
            p = r['params']
            if p.get('days') and i + 1 not in p['days']:
                continue
            if p.get('leave_after'):
                earliest = to_min(p['leave_after'])
                s = earliest if s is None else max(s, earliest)
            if p.get('return_before'):
                latest = to_min(p['return_before'])
                e = latest if e is None else min(e, latest)
        s = config.DEFAULT_DAY_START if s is None else s
        e = config.DEFAULT_DAY_END if e is None else e
        if i == 0 and core.get('arrival_time'):
            s = max(s, to_min(core['arrival_time']))
        if i == n - 1 and core.get('departure_time'):
            e = min(e, to_min(core['departure_time']))
        meals = []
        for meal, (lo, hi, dur) in config.MEALS.items():
            if meal == 'breakfast' and s > 8 * 60:
                continue               # breakfast at the hotel before leaving; not scheduled
            # a meal is part of the day only if it fits AND leaves time to get back before the day ends
            if max(s, lo) + dur + config.MEAL_RETURN_MARGIN <= e and max(s, lo) < hi:
                meals.append(meal)
        for r in reqs:
            if r['template'] == 'meal_slot' and (not r['params'].get('days') or i + 1 in r['params']['days']):
                if r['params']['meal'] not in meals:
                    meals.append(r['params']['meal'])
        days.append(Day(i + 1, config.WEEKDAYS[(start_index + i) % 7], s, e, meals))
    return days


def _names(req):
    p = req.get('params') or {}
    out = []
    for key in ('name', 'first', 'second', 'place'):
        if p.get(key) and p[key] != 'hotel':
            out.append(p[key])
    out += list((p.get('filter') or {}).get('names') or [])
    out += list(p.get('except_names') or [])
    return out


ZONE_WORDS = re.compile(r'\(.*?\)|\b(khu\s+)?(khô|nước|công viên nước|công viên văn hóa|khu vui chơi|combo)\b', re.I)


def resolve_name(store, name, role=None):
    """Places matching a name. role ('sightseeing' | 'food' | 'lodging') keeps only places of the role the
    requirement is about, when any exists ("Suối Tiên" in a visit is the park, not a restaurant named after it)."""
    hits = store.find_by_name(name, role)
    if not hits:
        stripped = re.sub(r'\s+', ' ', ZONE_WORDS.sub(' ', name)).strip(' -–,')
        if stripped and stripped != name:
            hits = store.find_by_name(stripped, role)
    if not hits:
        names = {fold(p.name): p for p in store.pois.values() if not role or p.role == role} or \
            {fold(p.name): p for p in store.pois.values()}
        close = difflib.get_close_matches(fold(name), list(names), n=3, cutoff=0.72)
        hits = [names[c] for c in close]
    distinct = {}
    for p in hits:
        distinct.setdefault(norm(p.name), []).append(p)
    return hits, distinct


def name_head(name):
    """Main part of a place name, before a dash, comma or bracket: 'Đầm Sen – Công viên Văn hóa ...' -> 'Đầm Sen'."""
    return re.split(r'\s+[–—-]\s+|\s*\(|,', name)[0]


def name_coverage(name, poi):
    """How well the user's words name this place: the main part of the name equal to the words first, then the
    share of the main part's words they cover ('Bạch Đằng' covers 'Công viên Bến Bạch Đằng' better than
    'Saigon WaterGo – Du ngoạn sông Sài Gòn từ Bạch Đằng')."""
    head, have = fold(name_head(poi.name)), fold(name)
    words = set(head.split())
    share = len(words & set(have.split())) / len(words) if words else 0.0
    return (head == have, round(share, 3))


def best_match(name, hits):
    return max(hits, key=lambda p: (name_coverage(name, p), p.quality))


def _name_roles(req):
    """(name, role) pairs of a requirement; role is None when the name may be any kind of place."""
    p = req.get('params') or {}
    role = ROLE.get(p.get('target')) if p.get('target') in ROLE else None
    if req.get('template') in ('order',):
        role = 'sightseeing'
    out = []
    for key in ('name', 'first', 'second'):
        if p.get(key) and p[key] != 'hotel':
            out.append((p[key], role))
    if p.get('place') and p['place'] != 'hotel':
        out.append((p['place'], None))
    out += [(n, role) for n in (p.get('filter') or {}).get('names') or []]
    out += [(n, role) for n in p.get('except_names') or []]
    return out


async def apply_runtime_filters(store, llm, reqs):
    for r in reqs:
        flt = (r.get('params') or {}).get('filter') or {}
        target = r['params'].get('target', 'sight')
        declarations = flt.get('new_tags') or []
        fresh = {tag['key'] for tag in declarations}
        await labels.complete_runtime_tags(store, llm, target, (key for key in flt.get('tags', ()) if key not in fresh))
        for nt in declarations:
            key = await labels.ensure_tag(store, llm, target, nt)
            flt.setdefault('tags', [])
            if key not in flt['tags']:
                flt['tags'].append(key)
        flt.pop('new_tags', None)


async def ground(spec, store, llm, *, bound_names=None, prepare_labels=True):
    core = spec['core']
    reqs = spec['requirements']
    g = Grounded(spec, _day_windows(core, reqs), party_people(core), travelers(core))
    g.resolved.update(bound_names or {})
    wide_env = _day_windows(core, [r for r in reqs if r['template'] not in ('day_window', 'meal_slot')])
    wide = _day_windows(core, [r for r in reqs if r['template'] != 'day_window'])
    narrow_env = _day_windows(core, [r for r in reqs if r['template'] != 'meal_slot'])
    for day, w, we, ne in zip(g.days, wide, wide_env, narrow_env):
        day.base_start, day.base_end, day.env_meals = w.start, w.end, ne.meals
        day.base_meals, day.base_env_meals = w.meals, we.meals
    for r in reqs:
        area = ((r.get('params') or {}).get('filter') or {}).get('area')
        if area:
            feature = areas.resolve(area['level'], area['name'])
            g.areas[r['id']] = ({'requested': area, 'boundary': areas.registry().summary(feature)} if feature
                               else {'requested': area, 'suggestions': areas.suggestions(area['level'], area['name'])})
    if any('boundary' not in entry for entry in g.areas.values()):
        return g
    # names
    for r in reqs:
        for name, role in _name_roles(r):
            if name in g.resolved or name in g.unresolved:
                continue
            hits, distinct = resolve_name(store, name, role)
            if not hits:
                g.unresolved.append(name)
            elif len(distinct) > 1 and not any(norm(name) == k for k in distinct):
                best = best_match(name, hits)
                g.ambiguous[name] = [(p.id, p.name) for p in sorted(hits, key=lambda p: p.id != best.id)]
                g.resolved[name] = [best.id]
            else:
                g.resolved[name] = [p.id for p in hits]
    if prepare_labels:
        await apply_runtime_filters(store, llm, reqs)
    # support
    for r in reqs:
        g.support[r['id']] = support_of(store, g, r)
    return g


def support_of(store, g, r):
    p = r.get('params') or {}
    t = r['template']
    target = p.get('target', 'sight')
    info = {'template': t}
    if t in ('count', 'only', 'prefer', 'avoid', 'timing', 'near', 'price_cap'):
        pool = store.by_role(ROLE.get(target, 'sightseeing'))
        flt = p.get('filter')
        check_rooms = target == 'hotel' and (flt or {}).get('area') is not None
        hits = [x for x in pool if any(labels.matches(store, target, x, flt, resolved=g.resolved, room=room)
                for room in ((x.rooms or [None]) if check_rooms else [None]))]
        info['matching'] = len(hits)
        info['pool'] = len(pool)
    if t == 'visit':
        info['matching'] = len(g.resolved.get(p.get('name'), []))
    if t == 'hotel_star':
        hotels = store.by_role('lodging')
        ok = [h for h in hotels if h.star[0] is not None and (p.get('min') is None or h.star[0] >= p['min'])
              and (p.get('max') is None or h.star[0] <= p['max'])]
        info.update(matching=len(ok), verified=len([h for h in ok if h.star[1] in ('official', 'platform_listed')]),
                    unknown=len([h for h in hotels if h.star[0] is None and h.star[1] == 'unknown']))
    if t == 'hotel_has':
        hotels = store.by_role('lodging')
        ok = [h for h in hotels if any(all(labels.hotel_tag_ok(store, h, tag, room) for tag in p.get('tags') or [])
                                       for room in h.rooms or [None])]
        info['matching'] = len(ok)
    return info
