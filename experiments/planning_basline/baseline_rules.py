"""Common tool contracts for the two Planning baselines."""
from travel_agent.planning import config
from travel_agent.planning.kb import areas
from travel_agent.planning.text import to_clock

RULES = """
set_trip accepts optional windows, e.g. "windows":[{"day":2,"return_before":1140}].
For each day the default earliest leave is 540 (09:00), latest return 1260 (21:00).
Only override a bound explicitly specified by the user. Use leave_after and/or return_before
in minutes from midnight. Omit windows when unspecified. Respect the returned bounds and
include all required meals even if you choose a shorter itinerary.
filter_labels and nearby accept optional "area":{"level":"district","name":"Quận 3"}
or "area":{"level":"ward","name":"Phường Sài Gòn"}. Use this for administrative
constraints. Area is mandatory for every hit when supplied, independent of match.
filter_labels accepts area alone. nearby also requires anchor_id and radius_km.
"""


def area_error(area):
    if area is None:
        return None
    if (not isinstance(area, dict) or area.get('level') not in areas.LEVELS
            or not isinstance(area.get('name'), str) or not area['name'].strip()):
        return {'error': 'area needs level district or ward and a non-empty name'}
    level, name = area['level'], area['name']
    if areas.resolve(level, name) is None:
        return {'error': 'Unresolved boundary', 'suggestions': areas.suggestions(level, name)}
    return None


def day_requirements(days, windows):
    """Build one bound per day from set_trip only, independent of any submitted schedule."""
    if not isinstance(windows, list):
        raise ValueError('windows must be a list')
    overrides = {}
    for item in windows:
        day = item.get('day') if isinstance(item, dict) else None
        if type(day) is not int or not 1 <= day <= days or day in overrides:
            raise ValueError('Use one window per specified day, numbered from 1')
        overrides[day] = item
    result = []
    for day in range(1, days + 1):
        item = overrides.get(day, {})
        lo = item.get('leave_after', config.DEFAULT_DAY_START)
        hi = item.get('return_before', config.DEFAULT_DAY_END)
        if type(lo) is not int or type(hi) is not int or not 0 <= lo < hi < 1440:
            raise ValueError('Expected 0 <= leave_after < return_before < 1440')
        result.append(dict(id=f'w{day}', kind='hard', priority=2, template='day_window',
                           source_text=f'Day {day}', params=dict(days=[day], leave_after=to_clock(lo),
                                                                 return_before=to_clock(hi))))
    return result
