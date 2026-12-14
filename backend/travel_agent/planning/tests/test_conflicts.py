import importlib.util
import unittest

from travel_agent.planning.tests import helpers
from travel_agent.planning.tests.helpers import grounded, make_spec, store

from travel_agent.planning import feasibility
from travel_agent.planning.candidates import max_person, select
from travel_agent.planning.verify import requirement

HAS_ORTOOLS = importlib.util.find_spec('ortools') is not None


class TicketCapTest(unittest.TestCase):
    def test_max_person(self):
        self.assertEqual(max_person({'per_person': [{'amount_vnd': 100_000}, {'amount_vnd': 250_000}]}), 250_000)

    def test_cap_is_checked_on_the_most_expensive_ticket(self):
        g = grounded(make_spec(1, [{'id': 'r1', 'template': 'price_cap',
                                    'params': {'target': 'sight', 'unit': 'person', 'amount': 200_000}}]))
        sight = store().by_role('sightseeing')[0]
        plan = {'days': [{'day': 1, 'events': [{'kind': 'sight', 'poi_id': sight.id, 'cost_vnd': 300_000,
                                                'max_person_vnd': 250_000}]}], 'costs': {}}
        # group average 150k would pass; the adult ticket of 250k breaks the cap
        self.assertEqual(requirement(store(), g, plan, g.hard()[0])['status'], 'fail')


class RelaxedHotelPoolTest(unittest.TestCase):
    def setUp(self):
        helpers.reset_runtime()

    def test_star_and_price_conflict_keeps_both_ways_of_breaking(self):
        g = grounded(make_spec(2, [{'id': 'g1', 'template': 'hotel_star', 'params': {'min': 5, 'max': 5}},
                                   {'id': 'g2', 'template': 'price_cap',
                                    'params': {'target': 'hotel', 'unit': 'night_room', 'amount': 300_000}}]))
        c = select(store(), g)
        self.assertTrue(c.hotels_relaxed)
        self.assertTrue(all(h.violates for h in c.hotels))
        self.assertEqual({rid for h in c.hotels for rid in h.violates}, {'g1', 'g2'})

    def test_satisfiable_hotels_are_not_relaxed(self):
        from travel_agent.planning import config
        g = grounded(make_spec(2, [{'id': 'g1', 'template': 'hotel_star', 'params': {'min': 3, 'max': 3}}]))
        c = select(store(), g)
        self.assertFalse(c.hotels_relaxed)
        valid = [h for h in c.hotels if not h.violates]
        self.assertEqual(len(valid), config.MAX_HOTEL_CANDIDATES)
        self.assertTrue(all(h.violates == ['g1'] for h in c.hotels if h.violates))   # alternatives for conflicts only
        self.assertTrue(all(h.poi.star[0] == 3 for h in valid))


@unittest.skipUnless(HAS_ORTOOLS, 'ortools not installed')
class SolverConflictTest(unittest.TestCase):
    """Strict is INFEASIBLE, the unsat core names exactly the conflicting requirements, relax still plans."""

    def setUp(self):
        helpers.reset_runtime()

    def solve(self, days, reqs):
        from travel_agent.planning.solver import solve_trip
        g = grounded(make_spec(days, reqs))
        feasibility.check(g, store())
        return solve_trip(store(), g, select(store(), g), seconds=10, alternatives=0)

    def assertCore(self, result, ids):
        self.assertEqual(result['solver_runs'][0]['status'], 'INFEASIBLE', result['solver_runs'])
        self.assertEqual(set(result['conflict_ids']), set(ids))
        self.assertIsNotNone(result['plan'], result['solver_runs'])
        self.assertEqual(result['mode'], 'relaxed')

    def test_two_counts(self):
        self.assertCore(self.solve(1, [
            {'id': 'g1', 'template': 'count', 'params': {'target': 'sight', 'filter': {}, 'op': '<=', 'k': 2}},
            {'id': 'g2', 'template': 'count', 'params': {'target': 'sight', 'filter': {}, 'op': '>=', 'k': 4}}]),
            ['g1', 'g2'])

    def test_trip_budget_and_hotel_star(self):
        # a 5-star room alone exceeds the trip budget; the conflict names both, not only the budget
        self.assertCore(self.solve(2, [
            {'id': 'g1', 'template': 'budget', 'params': {'category': 'total', 'amount': 1_900_000}},
            {'id': 'g2', 'template': 'hotel_star', 'params': {'min': 5, 'max': 5}}]), ['g1', 'g2'])

    def test_flight_time_and_dinner(self):
        # a core time that limits the day is a requirement 'core.departure_time' and is named in the conflict
        from travel_agent.planning.solver import solve_trip
        from travel_agent.planning.spec import model
        spec = make_spec(1, [{'id': 'g1', 'template': 'count', 'params': {
            'target': 'meal', 'filter': {'dishes': ['bún bò']}, 'scope': {'meals': ['dinner']}, 'op': '>=', 'k': 1}}],
            departure_time='15:00')
        spec['core_source_texts'] = ['chuyến bay về lúc 15h']
        spec = model.core_time_requirements(spec)
        self.assertEqual(spec['core']['departure_time'], None)
        g = grounded(spec)
        self.assertCore(solve_trip(store(), g, select(store(), g), seconds=10, alternatives=0),
                        ['core.departure_time', 'g1'])

    def test_hotel_star_and_room_price(self):
        self.assertCore(self.solve(2, [
            {'id': 'g1', 'template': 'hotel_star', 'params': {'min': 5, 'max': 5}},
            {'id': 'g2', 'template': 'price_cap', 'params': {'target': 'hotel', 'unit': 'night_room', 'amount': 300_000}},
            {'id': 'g3', 'template': 'count', 'params': {'target': 'sight', 'filter': {}, 'op': '>=', 'k': 2}}]),
            ['g1', 'g2'])

    def test_day_window_and_count(self):
        self.assertCore(self.solve(1, [
            {'id': 'g1', 'template': 'day_window', 'params': {'leave_after': '09:00', 'return_before': '10:30'}},
            {'id': 'g2', 'template': 'count', 'params': {'target': 'sight', 'filter': {}, 'op': '>=', 'k': 4}}]),
            ['g1', 'g2'])

    def test_day_window_and_meal_slot(self):
        self.assertCore(self.solve(1, [
            {'id': 'g1', 'template': 'day_window', 'params': {'return_before': '15:00'}},
            {'id': 'g2', 'template': 'meal_slot', 'params': {'days': [1], 'meal': 'dinner'}},
            {'id': 'g3', 'template': 'count', 'params': {'target': 'sight', 'filter': {}, 'op': '>=', 'k': 1}}]),
            ['g1', 'g2'])

    def test_named_place_required_and_avoided(self):
        # t246/t247: "phải ghé X" (visit or count by name) and "không ghé X" (avoid by name)
        for first in ({'id': 'g1', 'template': 'visit', 'params': {'target': 'sight', 'name': 'Chợ Bến Thành'}},
                      {'id': 'g1', 'template': 'count', 'params': {'target': 'sight', 'filter': {'names': ['Chợ Bến Thành']},
                                                                   'op': '>=', 'k': 1}}):
            with self.subTest(template=first['template']):
                self.assertCore(self.solve(2, [first, {'id': 'g2', 'template': 'avoid', 'params': {
                    'target': 'sight', 'filter': {'names': ['Chợ Bến Thành']}}}]), ['g1', 'g2'])

    def test_short_day_window_and_a_dinner_requirement(self):
        # t185/t221: a day that ends at 10:00 cannot hold a dinner; the conflict names both requirements
        self.assertCore(self.solve(1, [
            {'id': 'g1', 'template': 'day_window', 'params': {'return_before': '10:00'}},
            {'id': 'g2', 'template': 'count', 'params': {'target': 'meal', 'filter': {'dishes': ['bún bò']},
                                                        'scope': {'days': [1], 'meals': ['dinner']}, 'op': '>=', 'k': 1}}]),
            ['g1', 'g2'])

    def test_leave_before_is_a_latest_departure(self):
        from travel_agent.planning.verify import verify
        reqs = [{'id': 'g1', 'template': 'day_window', 'params': {'leave_before': '10:00'}},
                {'id': 'g2', 'template': 'count', 'params': {'target': 'meal', 'filter': {'dishes': ['bún bò']},
                                                            'scope': {'days': [1], 'meals': ['dinner']}, 'op': '>=', 'k': 1}},
                {'id': 'g3', 'template': 'count', 'params': {'target': 'sight', 'filter': {}, 'op': '>=', 'k': 3}}]
        result = self.solve(1, reqs)
        self.assertEqual(result['mode'], 'strict')
        day = result['plan']['days'][0]
        self.assertLessEqual(day['leave'], 10 * 60)
        self.assertGreater(day['return'], 17 * 60)            # the day goes on after 10:00 and holds a dinner
        g = grounded(make_spec(1, reqs))
        self.assertTrue(verify(store(), g, result['plan'])['all_hard_ok'])

    def test_required_place_over_the_ticket_cap(self):
        s = store()
        expensive = max((p for p in s.by_role('sightseeing') if p.name.startswith('Đầm Sen')), key=lambda p: p.quality)
        self.assertCore(self.solve(1, [
            {'id': 'g1', 'template': 'visit', 'params': {'target': 'sight', 'name': expensive.name}},
            {'id': 'g2', 'template': 'price_cap', 'params': {'target': 'sight', 'unit': 'person', 'amount': 10_000}}]),
            ['g1', 'g2'])


if __name__ == '__main__':
    unittest.main()
