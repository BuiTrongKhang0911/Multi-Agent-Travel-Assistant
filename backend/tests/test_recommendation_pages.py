import unittest
from unittest.mock import AsyncMock, Mock

from travel_agent.recommendation.label_search import LabelCatalogue, recommend_by_labels
from travel_agent.recommendation.planner.family_selector import FamilyRequest


class RecommendationPages(unittest.IsolatedAsyncioTestCase):
    async def test_filter_before_count_across_pages(self):
        rows = [{'poi': {'_id': f'{i:024x}', 'canonical_name': f'Quán {i}', 'planning_role': 'food',
                         'category': 'coffee_shop' if i == 130 else 'restaurant'}}
                for i in range(131)]
        repo = Mock()
        repo.sightseeing_tags.return_value = set()
        repo.pages.return_value = (rows[i:i+64] for i in range(0, len(rows), 64))
        repo.by_ids.side_effect = lambda ids: [r for r in rows if r['poi']['_id'] in ids]
        plan = {'searches': [{'target': 'meal', 'requested_count': 1, 'count_explicit': True,
                              'filter': {'tags': ['quan_ca_phe']}}]}
        result = await recommend_by_labels(FamilyRequest(request='Tìm 1 quán cà phê'),
            LabelCatalogue([], poi_repository=repo), AsyncMock(return_value=plan), None)
        group = result['search_results'][0]
        self.assertEqual(group['candidate_count'], 1)
        self.assertEqual(group['pois'][0]['_id'], rows[-1]['poi']['_id'])
        self.assertEqual(group['geography']['output_count'], len(rows))
