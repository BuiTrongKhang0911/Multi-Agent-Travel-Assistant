"""Tool policy and verifier for LLM-Modulo.

The verifier checks only that a plan is VALID, the same way for every request: right kind of place, opening hours,
no overlap and enough time to travel, minimum visit time, one visit per place, meals served, consistent hotel,
costs and tickets. It never sees the user's requirements, so it does not tell the agent which of them a plan breaks;
the agent checks those itself. This differs from the oracle verifier of ChinaTravel's LLM-Modulo (arXiv 2412.13682),
which also reports the violated constraints of the query, and which a deployed system could not have.

Trip windows come from set_trip or the benchmark defaults, never from finish or gold.
"""

from travel_agent.planning import config
from travel_agent.planning.spec.model import empty_spec
from baseline_rules import day_requirements
from metrics.planning import gold_context, score

NO_TRIP = {'environment_failures': {'trip': ['Chưa gọi set_trip. Khai báo số ngày và đoàn theo tin nhắn của khách.']}}
NOTE = ('Verifier chỉ kiểm tính hợp lệ của lịch (giờ mở cửa, trùng giờ, thời gian di chuyển, bữa ăn, chi phí, vé). '
        'Nó không kiểm yêu cầu của khách: tự đối chiếu từng yêu cầu với lịch trước khi nộp.')


async def dispatch(action, lookup):
    return await lookup(action)


def trip_spec(trip, windows):
    spec = empty_spec()
    spec['core'].update(days=trip['days'], start_weekday=trip['start_weekday'] or config.DEFAULT_WEEKDAY,
                        party={'adults': trip['adults'], 'seniors': trip['seniors'], 'students': 0,
                               'children': [{'age': a, 'height_cm': None} for a in trip['children_ages']]})
    spec['requirements'] = windows
    return spec


async def verify_submission(store, trip, plan):
    """(passed, rank, feedback). Rank orders submissions: valid first, then the fewest broken rules."""
    if trip is None:
        return False, (False, False, 0), NO_TRIP
    windows = day_requirements(trip['days'], trip.get('windows', []))
    case = {'case_id': 'verify', 'bound_names': {}, 'gold_spec': trip_spec(trip, windows)}
    result = score(store, await gold_context(store, case), plan, compact=True)
    env = {rule: item['errors'][:4] for rule, item in result['environment'].items() if item['errors']}
    passed = bool(result['environment_ok'] and result['delivered'])
    rank = (passed, result['delivered'], sum(item['status'] == 'pass' for item in result['environment'].values()))
    return passed, rank, {'environment_failures': env, 'note': NOTE}
