"""Offline regression checks for city scope and exclusive location contexts."""
import json
import unittest
from unittest.mock import patch

from travel_agent.orchestrator.orchestrator import RoutingInput
from travel_agent.recommendation.planner.family_selector import Location
from travel_agent.recommendation.planner.family_selector import SearchPlan, FamilyRequest
from travel_agent.recommendation.area_registry import BoundaryRegistry, validate_location_context
from travel_agent.recommendation.retriever.geography import filter_geography, named_pool


def poi(name,lat,lon):
    # All records deliberately claim HCMC: geometry, not their city text, must win.
    return {'poi':dict(fsq_place_id=name,canonical_name=name,latitude=lat,longitude=lon,city='Ho Chi Minh City')}


class GeographyScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.registry=BoundaryRegistry()

    def test_city_excludes_merged_provinces(self):
        records=[poi('d1',10.7731,106.7037),poi('cu_chi',11.006,106.513),
                 poi('can_gio',10.411,106.955),poi('thu_dau_mot',10.980,106.652),
                 poi('vung_tau',10.346,107.084),poi('missing',None,None)]
        pool,meta=filter_geography(records,Location(mode='named_area',city='Ho Chi Minh City'),{'city':'Ho Chi Minh City'})
        self.assertEqual({p['poi']['fsq_place_id'] for p in pool},{'d1','cu_chi','can_gio'})
        self.assertEqual(meta['basis'],'administrative_polygon')
        self.assertEqual(meta['areas'][0]['area_id'],'city_hcm_pre_merger')

    def test_city_union_preserves_legacy_inside_points(self):
        city=self.registry.resolve('TP.HCM','city')[0]
        districts=[f for f in self.registry.features if f['properties']['level']=='district']
        self.assertEqual(len(districts),22)
        for f in districts:
            p=f['properties']['inside_point']
            self.assertTrue(self.registry.covers(city,(p['longitude'],p['latitude'])))

    def test_explicit_district_and_ward_both_restrict_results(self):
        from travel_agent.recommendation.label_search import _mongo_area
        location = Location(mode='named_area', district='Quan 1', ward='Ben Thanh')
        scope, meta = _mongo_area(location, {})
        self.assertEqual([a['level'] for a in meta['areas']], ['district', 'ward'])
        self.assertIn('ward_geometry', scope)
        pool, _ = self.registry.filter([poi('market', 10.772, 106.698), poi('other', 10.7854, 106.6987)],
                                       district=location.district, ward=location.ward)
        self.assertEqual([x['poi']['fsq_place_id'] for x in pool], ['market'])

    def test_district_overrides_parent_city(self):
        records=[poi('d1',10.7731,106.7037),poi('binh_thanh',10.7951,106.7220)]
        pool,meta=filter_geography(records,Location(mode='named_area',city='Ho Chi Minh City',district='Quận 1'),{})
        self.assertEqual([r['poi']['fsq_place_id'] for r in pool],['d1'])
        self.assertEqual([a['level'] for a in meta['areas']],['district'])

    def test_current_ward_outside_old_city_is_not_expansion(self):
        # The registry may contain current units from the expanded city, but the
        # city polygon still bounds every named HCMC search.
        records=[poi('vung_tau',10.346,107.084)]
        pool,_=filter_geography(records,Location(mode='named_area',city='Ho Chi Minh City'),{})
        self.assertEqual(pool,[])

    def test_gps_default_and_explicit_radius(self):
        ctx=dict(city=None,ward=None,district=None,current_location=dict(latitude=10.7731,longitude=106.7037))
        records=[poi('origin',10.7731,106.7037),poi('two_km',10.7911,106.7037),poi('far',10.82,106.7037)]
        pool,meta=filter_geography(records,Location(mode='current_location'),ctx)
        self.assertEqual({r['poi']['fsq_place_id'] for r in pool},{'origin','two_km'})
        self.assertEqual((meta['radius_m'],meta['radius_basis']),(3000,'application_default'))
        pool,meta=filter_geography(records,Location(mode='current_location',radius_m=1000),ctx)
        self.assertEqual([r['poi']['fsq_place_id'] for r in pool],['origin'])
        self.assertEqual(meta['radius_basis'],'user')

    def test_mixed_location_rejected(self):
        pin=dict(latitude=10.7731,longitude=106.7037)
        for field,value in [('city','Ho Chi Minh City'),('district','Quận 1'),('ward','Phường Sài Gòn')]:
            ctx={field:value,'current_location':pin}
            with self.assertRaises(ValueError):validate_location_context(ctx)
            with self.assertRaises(ValueError):RoutingInput(query='Gợi ý café',**ctx)
            with self.assertRaises(ValueError):filter_geography([],Location(mode='current_location'),ctx)

    def test_planner_canonicalizes_registry_aliases(self):
        loc=Location(mode='named_area',city='TP.HCM',district='Q1')
        self.assertEqual((loc.city,loc.district),('Ho Chi Minh City','Quận 1'))
        ward=Location(mode='named_area',city='Sai Gon',ward='Ben Thanh')
        self.assertEqual(ward.ward,'Phường Bến Thành')
        with self.assertRaises(ValueError):Location(mode='named_area',city='Ho Chi Minh City',district='Quận 999')
        with self.assertRaises(ValueError):Location(mode='named_area',city='Area A')

    def test_planner_schema_has_no_rating_switch(self):
        values=dict(families=['food_drink'],search_query='café',requested_count=2,
                    location=dict(mode='named_area',city='TP.HCM'),time=None,cost=None,criteria=[],well_known=False)
        plan=SearchPlan.model_validate(values)
        self.assertNotIn('rating',plan.model_dump())
        self.assertNotIn('rating',SearchPlan.model_json_schema()['properties'])
        with self.assertRaises(ValueError):SearchPlan.model_validate({**values,'rating':False})

    def test_retriever_and_pipeline_always_score_rating(self):
        import asyncio
        import numpy as np
        from travel_agent.recommendation import pipeline
        from travel_agent.recommendation.retriever.hybrid_search import retrieve
        class Models:
            def documents(self,texts):return np.ones((len(texts),2))
            def encode(self,texts):return np.ones((len(texts),2))
            def rerank(self,query,texts):return np.zeros(len(texts))
        low=poi('low',10.7731,106.7037);high=poi('high',10.7732,106.7038)
        for record,score in [(low,3.0),(high,4.8)]:
            record['poi']['family']=['food_drink']
            record['poi']['rating']=[dict(source='Google Maps',score=score,scale=5,review_count=1000)]
        records=[low,high]
        values=dict(families=['food_drink'],search_query='café',requested_count=1,
                    location=dict(mode='named_area',city='TP.HCM',district='Q1'),time=None,cost=None,criteria=[],well_known=False)
        async def planner(*args):return values
        with patch('travel_agent.recommendation.retriever.hybrid_search.bm25_rank',return_value=[]):
            ranked=retrieve(records,'café',2,Models())
            self.assertEqual(ranked[0]['poi']['fsq_place_id'],'high')
            self.assertGreater(ranked[0]['scores']['rating']['bonus'],0)
            result=asyncio.run(pipeline.recommend(FamilyRequest(request='Một quán café',context=json.dumps({'city':'Ho Chi Minh City','district':'Quận 1'})),
                records,planner,Models()))
        self.assertEqual(result['geography']['basis'],'administrative_polygon')
        self.assertEqual(result['search_plan']['location']['district'],'Quận 1')
        self.assertNotIn('rating',result['search_plan'])
        self.assertEqual(result['retrieval']['rating_scoring'],'always_on')
        self.assertEqual(result['retrieval']['rating_review_share'],0.4)
        self.assertEqual(result['candidates'][0]['poi']['fsq_place_id'],'high')
        self.assertEqual([poi['fsq_place_id'] for poi in result['pois']], ['high'])


if __name__=='__main__':unittest.main()
