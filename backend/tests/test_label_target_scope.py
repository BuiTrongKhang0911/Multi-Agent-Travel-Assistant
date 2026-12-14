import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from travel_agent.planning.kb.store import Store
from travel_agent.planning.live_candidates import planning_store_for_request
from travel_agent.recommendation.label_search import LabelCatalogue, _mongo_candidate_pages
from travel_agent.shared.labels import tagging


class LabelTargetTests(unittest.TestCase):
    def setUp(self):
        self.repo = Mock()
        self.repo.sightseeing_tags.return_value = {'ngoai_troi', 'trong_nha'}
        self.repo.pages.return_value = []
        self.repo.by_ids.return_value = []
        self.repo.tag_ids.return_value = {'food-1'}
        self.labels = Mock()
        self.tags = {
            'ngoai_troi': dict(role='food', vi=['sân vườn'], coverage='full',
                               storage='separate_assignments', former_keys=['san_vuon']),
            'trong_nha': dict(role='food', vi=['máy lạnh'], coverage='full',
                              storage='separate_assignments'),
        }
        self.labels.load.return_value = self.tags, {}
        self.catalogue = LabelCatalogue([], poi_repository=self.repo, label_repository=self.labels)

    def test_catalogue_keeps_both_meanings(self):
        tags = self.catalogue.planner_tags()
        self.assertEqual(tags['sight']['ngoai_troi']['vi'], ['ngoài trời'])
        self.assertEqual(tags['meal']['ngoai_troi']['vi'], ['sân vườn'])
        self.assertNotIn('ngoai_troi', tags['hotel'])
        self.assertNotIn('san_vuon', tagging.tag_keys(self.catalogue,'sight'))
        self.assertEqual(tagging.runtime_key_for_target(self.catalogue,'meal','san_vuon'), 'ngoai_troi')
        self.assertNotIn('sân vườn', self.catalogue.all_sight_tags()['ngoai_troi']['vi'])

    def test_recommendation_only_filters_runtime_in_its_own_role(self):
        flt = {'match':'all', 'tags':['ngoai_troi']}
        for target in ('sight','meal'):
            search = SimpleNamespace(target=target, text_query=None)
            _mongo_candidate_pages(self.catalogue, search, flt, {})
            if target == 'sight':
                self.repo.tag_ids.assert_not_called()
                self.assertNotIn('ids', self.repo.pages.call_args.kwargs)
            else:
                self.repo.tag_ids.assert_called_once_with('ngoai_troi')
                self.assertEqual(self.repo.pages.call_args.kwargs['ids'], {'food-1'})

    def test_planning_filters_after_reading_all_pages_with_role_specific_labels(self):
        self.labels.load.return_value = self.tags, {'food-1': {'ngoai_troi': 'D'}}
        base = Store([], label_repository=self.labels, available_sight_tags={'ngoai_troi','trong_nha'})
        def pages(role, **kwargs):
            yield [{'poi': {'_id': role+'-0', 'planning_role': role}}]
            yield [{'poi': {'_id': role+'-1', 'planning_role': role,
                            'labels': [{'tag': 'trong_nha', 'relation': 'D'}] if role=='sightseeing' else []}}]
        self.repo.pages.side_effect = pages
        spec = {'core': {'days': 2}, 'requirements': []}
        store = planning_store_for_request(self.repo, base, spec, [], {}, [])
        self.assertEqual(store.pois['food-1'].labels, {'ngoai_troi': 'D', 'san_vuon': 'D'})
        self.assertEqual(store.pois['sightseeing-1'].labels, {'trong_nha': 'D'})
        self.assertIn('lodging-1', store.pois)
        self.assertTrue(all(not call.kwargs.get('limit') for call in self.repo.pages.call_args_list))

    def test_builtin_wins_even_for_same_role_and_stale_assignments(self):
        self.tags['ngoai_troi']['role'] = 'sightseeing'
        self.labels.load.return_value = self.tags, {'p':{'ngoai_troi':'U'}}
        store = Store([{'_id':'p','canonical_name':'A','planning_role':'sightseeing',
                        'labels':[{'tag':'ngoai_troi','relation':'D'}]}],label_repository=self.labels)
        self.assertEqual(store.pois['p'].labels['ngoai_troi'],'D')
        self.assertNotIn('ngoai_troi',tagging.runtime_tags_for_target(store,'sight'))
        self.assertIsNone(tagging.runtime_key_for_target(store,'sight','san_vuon'))

    def test_hotel_meeting_all_constraints_after_first_fifty(self):
        from tests.poi_fixture import fixture_records, MemoryLabelRepository
        from travel_agent.planning.tests.helpers import make_spec, run
        from travel_agent.planning.grounding import ground
        from travel_agent.planning.candidates import select

        hotel = next(row for row in fixture_records() if row['poi']['canonical_name'].startswith('Aluna '))
        first = [{'poi': dict(hotel['poi'], _id=f'other-{i}', star_rating=None)} for i in range(50)]
        self.repo.pages.side_effect = lambda role, **kw: [first, [hotel]] if role == 'lodging' else []
        base = Store([], label_repository=MemoryLabelRepository())
        spec = make_spec(2, [
            dict(id='r1', template='hotel_star', params=dict(min=3, max=3)),
            dict(id='r2', template='hotel_has', params=dict(tags=['bai_do_xe'])),
            dict(id='r3', template='count', params=dict(target='hotel', op='>=', k=1,
                 filter=dict(area=dict(level='district', name='Quận 1')))),
        ])
        store = planning_store_for_request(self.repo, base, spec, [], {}, [])
        candidates = select(store, run(ground(spec, store, None, prepare_labels=False)))
        self.assertFalse(candidates.hotels_relaxed)
        self.assertEqual([h.poi.id for h in candidates.hotels if not h.violates], [hotel['poi']['_id']])
