"""Choose the ticket(s) for one visit. Pure code over the poi_v2 cost fields (no LLM).

    plan = select_ticket(poi, party, weekday='saturday', require_covers=['khu_nuoc'])

Steps (see DATA_IMPROVEMENT_PLAN.md, ticket selection):
 1. Context filter: weekdays, valid_from/valid_to, and per person: height, age, audience, residency.
 2. Requirement filter: explicit variant, and covers that must include every required zone.
 3. Choose one variant for the whole party: smallest covers set, then a variant with an is_default ticket,
    then the lowest total. prefer='cheapest' ranks by total only.

party: list of {'kind': 'adult'|'child'|'senior'|'student'|'concession'|'disabled',
                'height_cm': int|None, 'age': int|None, 'residency': 'vn'|'foreign'|None}
"""
from __future__ import annotations

from .poi_facts import cost_amount

_UNSET = 99


def visit_prices(poi, weekday=None, on_date=None):
    """An applicable default spend is the whole visit, including any cover charge."""
    estimates = [(i, c) for i, c in enumerate(poi.get('costs') or [])
                 if c.get('type') == 'estimated_spending' and c.get('is_default')
                 and c.get('unit') == 'person' and c.get('variant') != 'su_kien'
                 and (cost_amount(c) or 0) > 0 and applicable(c, weekday, on_date)]
    return estimates or [(i, c) for i, c in _tickets(poi) if applicable(c, weekday, on_date)]


def _tickets(poi):
    return [(i, c) for i, c in enumerate(poi.get('costs') or [])
            if c.get('type') in ('entrance', 'performance') and c.get('variant') != 'su_kien'
            and cost_amount(c) is not None]


def _universal(item):
    """A free ticket that does not belong to a package (e.g. toddlers): valid with every variant."""
    return not item.get('variant') and not item.get('covers') and cost_amount(item) == 0


def applicable(item, weekday=None, on_date=None):
    if weekday and item.get('weekdays') and weekday not in item['weekdays']:
        return False
    if on_date:
        if item.get('valid_from') and on_date < item['valid_from']:
            return False
        if item.get('valid_to') and on_date > item['valid_to']:
            return False
    return True


def fits_person(item, person, *, assume_residency=False):
    """assume_residency: a person whose residency is unknown may use a residency-specific ticket (estimate)."""
    audience = item.get('audience') or 'general'
    kind = person.get('kind', 'adult')
    height, age = person.get('height_cm'), person.get('age')
    residency = person.get('residency')
    if item.get('residency') and item['residency'] != residency and not (assume_residency and residency is None):
        return False
    if height is not None:
        if item.get('min_height_cm') is not None and height < item['min_height_cm']:
            return False
        if item.get('max_height_cm') is not None and height >= item['max_height_cm']:
            return False
    if age is not None:
        if item.get('min_age') is not None and age < item['min_age']:
            return False
        if item.get('max_age') is not None and age > item['max_age']:
            return False
    if audience == 'general':
        # a child without height or age cannot be sure to qualify for an adult ticket
        return not (kind == 'child' and height is None and age is None)
    if audience == 'child':
        return kind == 'child'
    return kind == audience          # senior, student, concession, disabled need the matching person kind


def select_ticket(poi, party, *, weekday=None, on_date=None, require_covers=(), variant=None, prefer='default'):
    """Return {'variant', 'total_vnd', 'covers', 'per_person': [{'person', 'item', 'amount_vnd'}]} or None."""
    need = set(require_covers or ())
    items = visit_prices(poi, weekday, on_date)
    if variant:
        items = [(i, c) for i, c in items if c.get('variant') == variant or _universal(c)]
    if need:
        items = [(i, c) for i, c in items if _universal(c) or need <= set(c.get('covers') or ())]
    universal = [(i, c) for i, c in items if _universal(c)]
    groups = {}
    for i, c in items:
        if not _universal(c):
            groups.setdefault(c.get('variant'), []).append((i, c))
    if not groups and universal and not need and not variant:
        # Free place (e.g. a market or a church): the free ticket is the whole offer, not an add-on.
        groups[None] = []
    plans = []
    for key, members in groups.items():
        pool = members + universal
        chosen, total = [], 0.
        for n, person in enumerate(party):
            options = [(cost_amount(c), i) for i, c in pool if fits_person(c, person)]
            assumed = False
            if not options and person.get('residency') is None:
                # The place only lists tickets for one residency (e.g. "khách trong nước") and the party did
                # not say theirs: use that price as an estimate instead of making the place unvisitable.
                options = [(cost_amount(c), i) for i, c in pool if fits_person(c, person, assume_residency=True)]
                assumed = bool(options)
            if not options:
                break
            amount, index = min(options)
            chosen.append({'person': n, 'item': index, 'amount_vnd': amount, **({'assumed_residency': True}
                                                                               if assumed else {})})
            total += amount
        else:
            sizes = [len(c.get('covers') or ()) or _UNSET for i, c in members] or [_UNSET]
            plans.append({'variant': key, 'total_vnd': total, 'per_person': chosen,
                          'covers': sorted({z for _, c in members for z in c.get('covers') or ()}),
                          '_rank': (0, total) if prefer == 'cheapest'
                          else (min(sizes), not any(c.get('is_default') for _, c in members or pool), total)})
    if not plans:
        return None
    best = min(plans, key=lambda p: p['_rank'])
    best.pop('_rank')
    return best
