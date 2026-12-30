"""Contract for all-in sightseeing budgets."""
from datetime import date
from types import SimpleNamespace
from unittest import TestCase

from travel_agent.planning.kb.ticket_select import select_ticket
from travel_agent.recommendation.label_search import _sight_prices, _render_price


class SpendingTests(TestCase):
    def test_total_is_not_added_to_admission(self):
        for ticket in (0, 90000):
            costs = [
                dict(type='entrance', amount=ticket, currency_code='VND'),
                dict(type='food_item', amount=120000, currency_code='VND', unit='drink'),
                dict(type='estimated_spending', amount=ticket + 120000, currency_code='VND',
                     unit='person', is_default=True),
            ]
            poi = dict(costs=costs)
            plan = select_ticket(poi, [dict(kind='adult')] * 2, prefer='cheapest')
            self.assertEqual(plan['total_vnd'], 2 * (ticket + 120000))
            self.assertEqual(plan['per_person'][0]['item'], 2)
            options = list(_sight_prices(SimpleNamespace(raw=poi), date(2026, 12, 28), set()))
            self.assertEqual([p['amount'] for p, _ in options], [ticket + 120000])
            self.assertIn('VND/người', _render_price(options[0][0], True))

    def test_inapplicable_estimate_keeps_original_ticket(self):
        poi = dict(costs=[
            dict(type='performance', amount=90000, currency_code='VND'),
            dict(type='estimated_spending', amount=200000, currency_code='VND',
                 unit='person', is_default=True, weekdays=['sunday']),
        ])
        self.assertEqual(select_ticket(poi, [dict(kind='adult')], weekday='monday')['total_vnd'], 90000)
