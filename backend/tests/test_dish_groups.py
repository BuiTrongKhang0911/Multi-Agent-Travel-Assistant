import unittest
from unittest.mock import Mock, patch

from travel_agent.planning.kb.store import Store
from travel_agent.planning.spec.parser import system_prompt
from travel_agent.recommendation.label_search import LabelCatalogue
from travel_agent.shared.labels.catalogue import snapshot_definitions
from travel_agent.shared.labels.repository import MongoLabelRepository
from travel_agent.shared.labels.tagging import matches


class DishGroups(unittest.TestCase):
    def test_both_planners_read_group_examples_from_mongo(self):
        db = {k: Mock() for k in ('labels', 'pois', 'tags')}
        db['labels'].find.side_effect = lambda query, *args: [
            dict(row) for row in snapshot_definitions() if row['origin'] == query['origin']]
        repo = MongoLabelRepository(db)
        with patch('travel_agent.planning.kb.store.offline_catalogue', side_effect=AssertionError):
            planning = Store([], label_repository=repo)
            rec = LabelCatalogue([], label_repository=repo).planner_tags()['meal']
        prompt = system_prompt(planning)
        self.assertEqual(len(planning.dish_groups), 13)
        for key, members in planning.dish_groups.items():
            self.assertTrue(members)
            self.assertEqual(rec[key]['members'], members)
            self.assertIn(', '.join(members), prompt)
            self.assertTrue(rec[key]['definition'])

    def test_group_members_do_not_imply_a_direct_match(self):
        rows = [{'_id': str(i), 'canonical_name': key, 'planning_role': 'food',
                 'category': 'restaurant', 'dining': {'dish_tags': [{'tag': key}]}}
                for i, key in enumerate(('phở', 'món nước', 'món khô'))]
        for cls, field in ((Store, 'dishes'), (LabelCatalogue, 'tags')):
            store = cls(rows)
            self.assertIn('phở', store.dish_groups['món nước'])
            self.assertEqual(store.dishes_in('mon_kho'), {'món khô'})
            for key, expected in [('món nước', '1'), ('phở', '0'), ('món khô', '2')]:
                hits = [p.id for p in store.pois.values() if matches(store, 'meal', p, {field: [key]})]
                self.assertEqual(hits, [expected])
