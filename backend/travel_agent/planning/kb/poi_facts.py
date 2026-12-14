"""Single place for values derived from a poi_v2 record (never stored in the data file).

See DATA_IMPROVEMENT_PLAN.md section 0.1. Pure functions; no I/O.
"""
from __future__ import annotations

import math
import re
import statistics

CENTER = (10.7798, 106.6990)   # Notre-Dame Cathedral Basilica of Saigon
MEALS = {'breakfast': (6 * 60, 8 * 60, 30), 'lunch': (11 * 60, 13 * 60, 60), 'dinner': (17 * 60, 19 * 60, 45)}
WEEKDAYS = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')
VERIFIED_STAR = ('official', 'platform_listed', 'text_mention')


NOT_MAIN_MEAL = re.compile(r'(cafe|coffee|bakery|dessert|ice_cream|tea|juice|smoothie|bingsu|sweet_soup|'
                           r'che_stall|sugarcane|deli|grilled_skewer)')
MAIN_MEAL = re.compile(r'(restaurant|hotpot|hot_pot|noodle|porridge|pho|com_tam|broken_rice|bun_|banh_canh|'
                       r'banh_xeo|banh_cuon|banh_uot|hu_tieu|mi_quang|food_court|buffet|steakhouse|bistro|'
                       r'kebab|pizza|sushi|bo_ne|hue_food_stall|banh_mi|dinner_cruise|street_food)')


def serves_main_meal(cat):
    if NOT_MAIN_MEAL.search(cat) and 'restaurant' not in cat:
        return False
    if MAIN_MEAL.search(cat):
        return True
    return None


def _num(v):
    return type(v) in (int, float) and math.isfinite(v)


def cost_amount(item):
    """amount, or range midpoint; None when not a valid VND value."""
    if item.get('currency_code') != 'VND':
        return None
    if _num(item.get('amount')):
        return float(item['amount'])
    rng = item.get('range') or {}
    if _num(rng.get('min_amount')) and _num(rng.get('max_amount')):
        return (rng['min_amount'] + rng['max_amount']) / 2
    return None


def valid_rooms(poi):
    return [c for c in poi.get('costs') or [] if c.get('type') == 'room' and cost_amount(c) is not None
            and type((c.get('room') or {}).get('capacity_adults')) is int]


def default_tickets(poi, weekday=None):
    """Default ticket entries applicable on weekday (all defaults when weekday is None)."""
    out = [c for c in poi.get('costs') or [] if c.get('is_default') and cost_amount(c) is not None]
    if weekday:
        out = [c for c in out if not c.get('weekdays') or weekday in c['weekdays']]
    return out


def distance_km(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371.0088 * 2 * math.asin(math.sqrt(min(1., h)))


def distance_to_center_km(poi):
    return round(distance_km((poi['latitude'], poi['longitude']), CENTER), 1)


def zone(poi):
    d = distance_to_center_km(poi)
    return 'central' if d < 3 else 'inner' if d < 8 else 'suburban' if d < 20 else 'outer'


def _minutes(clock):
    h, m = clock.split(':')
    return int(h) * 60 + int(m)


def intervals(poi, weekday):
    """Opening intervals in minutes for weekday, including the previous day's overnight period."""
    index = WEEKDAYS.index(weekday)
    out = []
    for offset in (-1, 0):
        day = WEEKDAYS[(index + offset) % 7]
        for p in (poi.get('opening_hours') or {}).get('weekly_periods') or []:
            if p['day_of_week'] != day:
                continue
            a = _minutes(p['opens_at'])
            b = 1440 if p['closes_at'] == '24:00' else _minutes(p['closes_at'])
            if b <= a:
                b += 1440
            a, b = a + offset * 1440, b + offset * 1440
            if b > 0:
                out.append((max(0, a), b))
    return sorted(out)


def meal_periods(poi):
    """{meal: True/False/None}: override first, else inferred from opening hours on any weekday."""
    dining = poi.get('dining') or {}
    override = dining.get('meal_periods_override') or {}
    if (poi.get('opening_hours') or {}).get('status') == 'unknown':
        return {m: override.get(m) for m in MEALS}
    out = {}
    for meal, (lo, hi, length) in MEALS.items():
        if meal in override:
            out[meal] = override[meal]
            continue
        out[meal] = any(a <= hi - 1 and max(a, lo) + length <= b for d in WEEKDAYS for a, b in intervals(poi, d))
    return out


def meal_cost_per_person(poi):
    """(amount, basis). Override, else per-person sets, else median food item. Excludes parking/entrance/service."""
    dining = poi.get('dining') or {}
    if dining.get('meal_cost_override'):
        o = dining['meal_cost_override']
        return o['amount'], o['basis']
    sets = []
    for c in poi.get('costs') or []:
        if c.get('type') != 'meal_set' or cost_amount(c) is None:
            continue
        size = c.get('party_size') or (1 if c.get('unit') in (None, 'person', 'set') else None)
        if c.get('unit') == 'shared_portion':
            size = size or 2
        if size:
            sets.append(cost_amount(c) / size)
    if sets:
        return statistics.median(sets), 'set_meal_per_person'
    items = [cost_amount(c) for c in poi.get('costs') or [] if c.get('type') == 'food_item' and cost_amount(c) is not None]
    if items:
        return statistics.median(items), 'single_dish_price'
    return None, 'unknown'


def dish_price(poi):
    items = [cost_amount(c) for c in poi.get('costs') or [] if c.get('type') == 'food_item' and cost_amount(c) is not None]
    return statistics.median(items) if items else None


def issues(poi):
    """Data-quality issue codes (DATA_IMPROVEMENT_PLAN.md D14)."""
    role, out = poi['planning_role'], []
    if not (_num(poi.get('latitude')) and _num(poi.get('longitude'))):
        out.append('missing_coordinates')
    status = (poi.get('opening_hours') or {}).get('status')
    if status == 'unknown':
        out.append('opening_hours_unknown')
    elif status == 'project_default':
        out.append('opening_hours_project_default')
    if role == 'sightseeing':
        if not poi.get('visit_duration'):
            out.append('missing_visit_duration')
        defaults = default_tickets(poi)
        if not defaults:
            out.append('missing_default_price')
        if defaults and not any(not c.get('weekdays') or {'saturday', 'sunday'} & set(c['weekdays']) for c in defaults):
            out.append('weekend_price_missing')
        if 'onsite_dining' in poi and poi['onsite_dining'].get('cost_per_person_vnd') is None:
            out.append('onsite_meal_cost_unknown')
    if role == 'lodging':
        rooms = [c for c in poi.get('costs') or [] if c.get('type') == 'room']
        if any((c.get('room') or {}).get('capacity_adults') is None for c in rooms):
            out.append('room_capacity_unknown')
        if not rooms or any(cost_amount(c) is None for c in rooms):
            out.append('room_price_unknown')
        if (poi.get('star_rating') or {}).get('status') == 'unknown':
            out.append('star_rating_unknown')
    if role == 'food':
        dining = poi.get('dining') or {}
        if dining.get('serves_main_meal') is None:
            out.append('serves_main_meal_unknown')
        if meal_cost_per_person(poi)[0] is None:
            out.append('meal_cost_unknown')
        if any(v is None for v in meal_periods(poi).values()):
            out.append('meal_periods_unknown')
    return out


BLOCKING = {'missing_coordinates', 'opening_hours_unknown', 'missing_visit_duration', 'missing_default_price',
            'meal_cost_unknown', 'serves_main_meal_unknown'}


def schedulable(poi):
    role = poi['planning_role']
    if role not in ('sightseeing', 'food', 'lodging'):
        return False
    found = set(issues(poi))
    if role == 'lodging':
        return not found & {'missing_coordinates'} and bool(valid_rooms(poi))
    if role == 'food' and (poi.get('dining') or {}).get('serves_main_meal') is False:
        return False
    return not found & BLOCKING
