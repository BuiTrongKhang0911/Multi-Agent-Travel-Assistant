import unittest
from types import SimpleNamespace

from pydantic import ValidationError

from travel_agent.recommendation.label_search import _mongo_scope, _apply_facilities
from travel_agent.recommendation.planner.label_planner import Search, _explicit_leading_count


class RecommendationAnchorTests(unittest.TestCase):
    def test_linked_place_uses_given_coordinates_and_radius(self):
        search = Search(target='meal', filter={}, location={
            'mode': 'near_place', 'anchor_ref': 'ref_1', 'radius_m': 3000})
        poi = {'_id': 'market', 'latitude': 10.77, 'longitude': 106.69}
        scope, meta = _mongo_scope(search, {}, {'ref_1': {'poi': poi}}, 500, None)
        self.assertEqual(scope['origin'], (10.77, 106.69))
        self.assertEqual(scope['radius'], 3000)
        self.assertEqual(meta['anchor_ref'], 'ref_1')
        self.assertNotIn('anchor_ref', search.model_dump())
        self.assertNotIn('anchor_radius_m', Search.model_json_schema()['properties'])

    def test_named_place_without_reference(self):
        search = Search(target='meal', filter={}, location={
            'mode': 'near_place', 'landmark': {'name': 'Chợ Bến Thành'}, 'radius_m': 3000})
        self.assertIsNone(search.anchor_ref)

    def test_invalid_anchor_combinations(self):
        for location in (
            {'mode': 'near_place'},
            {'mode': 'near_place', 'anchor_ref': 'ref_0'},
            {'mode': 'near_place', 'anchor_ref': 'ref_1', 'landmark': {'name': 'Chợ Bến Thành'}},
            {'mode': 'current_location', 'anchor_ref': 'ref_1'},
            {'mode': 'named_area', 'district': 'Quận 1', 'anchor_ref': 'ref_1'},
        ):
            with self.subTest(location=location), self.assertRaises(ValidationError):
                Search(target='meal', filter={}, location=location)


class RecommendationFiltersTests(unittest.TestCase):
    def test_venue_count_is_not_a_radius_or_star_level(self):
        self.assertEqual(_explicit_leading_count('Mình đang tìm 1 sở thú.'), 1)
        self.assertEqual(_explicit_leading_count('Gợi ý hai công viên'), 2)
        self.assertIsNone(_explicit_leading_count('Tìm khách sạn 4 sao trong 2 km'))

    def test_accessible_restroom_does_not_imply_accessible_entrance(self):
        poi = SimpleNamespace(raw={'facilities': ['wheelchair_accessible_restroom']},
                              labels={'loi_vao_xe_lan': 'U', 'nha_ve_sinh': 'U'})
        _apply_facilities(poi)
        self.assertEqual(poi.labels['nha_ve_sinh'], 'D')
        self.assertEqual(poi.labels['nha_ve_sinh_ho_tro_xe_lan'], 'D')
        self.assertEqual(poi.labels['loi_vao_xe_lan'], 'U')

    def test_ordinary_restroom_does_not_imply_accessibility(self):
        poi = SimpleNamespace(raw={'facilities': ['toilets', 'wheelchair_accessible_parking']}, labels={})
        _apply_facilities(poi)
        self.assertEqual(poi.labels, {'nha_ve_sinh': 'D'})
