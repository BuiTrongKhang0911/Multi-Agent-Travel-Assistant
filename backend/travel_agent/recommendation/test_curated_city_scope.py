"""Regressions for curated HCMC data versus explicit district/ward/radius scope."""
import unittest
from unittest.mock import patch

from travel_agent.poi_identity import canonical_poi_id, poi_identity
from travel_agent.recommendation.planner.family_selector import Location
from travel_agent.recommendation.retriever.data_loader import HCMC_SCOPE, PLANNING_SOURCE, load_sources
from travel_agent.recommendation.retriever.geography import filter_geography


class CuratedCityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records, _ = load_sources([PLANNING_SOURCE])

    def test_curated_city_keeps_all_rows_without_polygon(self):
        with patch('travel_agent.recommendation.retriever.geography.filter_named_boundaries',
                   side_effect=AssertionError('City polygon must not run')):
            rows, meta = filter_geography(self.records, Location(mode='named_area', city='TP.HCM'))
        self.assertEqual(len(rows), len(self.records))
        self.assertEqual(meta['basis'], 'curated_city_dataset')
        self.assertIn(canonical_poi_id('local_dai_nam_tourist_complex'), {poi_identity(r['poi']) for r in rows})
        self.assertTrue(any('Suối Tiên' in r['poi']['canonical_name'] for r in rows))
        self.assertTrue(all(r['_source_scope'] == HCMC_SCOPE for r in rows))

    def test_district_still_uses_polygon(self):
        rows, meta = filter_geography(self.records, Location(mode='named_area', city='TP.HCM', district='Q1'))
        self.assertEqual(meta['basis'], 'administrative_polygon')
        self.assertNotIn(canonical_poi_id('local_dai_nam_tourist_complex'), {poi_identity(r['poi']) for r in rows})

    def test_untrusted_same_city_text_still_uses_polygon(self):
        fake = {'poi': dict(fsq_place_id='hanoi', latitude=21.04, longitude=105.84, city='Ho Chi Minh City')}
        rows, meta = filter_geography([fake], Location(mode='named_area', city='TP.HCM'))
        self.assertFalse(rows)
        self.assertNotEqual(meta.get('basis'), 'curated_city_dataset')

    def test_other_city_not_given_hcm_pool(self):
        # The present planner rejects other cities; check the geography layer
        # independently so a future multi-city planner cannot inherit this pool.
        rows, _ = filter_geography(self.records, Location.model_construct(mode='named_area', city='Hanoi'))
        self.assertFalse(rows)

    def test_ward_still_uses_polygon(self):
        _, meta = filter_geography(self.records, Location(mode='named_area', city='TP.HCM', ward='Ben Thanh'))
        self.assertEqual(meta['basis'], 'administrative_polygon')

    def test_mixed_sources_do_not_get_dataset_bypass(self):
        fake = {'poi': dict(fsq_place_id='hanoi', latitude=21.04, longitude=105.84, city='Ho Chi Minh City')}
        rows, meta = filter_geography(self.records + [fake], Location(mode='named_area', city='TP.HCM'))
        self.assertNotEqual(meta.get('basis'), 'curated_city_dataset')
        self.assertNotIn('hanoi', {poi_identity(r['poi']) for r in rows})

    def test_radius_is_preserved(self):
        rows, meta = filter_geography(self.records, Location(mode='current_location', radius_m=500),
            {'current_location': {'latitude': 10.7731, 'longitude': 106.7037}})
        self.assertEqual(meta['basis'], 'haversine_stored_coordinates')
        self.assertNotIn(canonical_poi_id('local_dai_nam_tourist_complex'), {poi_identity(r['poi']) for r in rows})


if __name__ == '__main__':
    unittest.main()
