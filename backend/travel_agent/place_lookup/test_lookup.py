"""Offline identity/radius/error-flow regression tests; no API or local models."""
import asyncio
import json
import unittest
from unittest.mock import patch

from .retriever import location_conflict, retrieve_names
from .resolver import resolve_place, PlaceLookupError


def record(identity,name,lat=10.7731,lon=106.7037,family='culture_heritage'):
    return {'poi':{'fsq_place_id':identity,'canonical_name':name,'category':'cafe' if family=='food_drink' else 'museum',
                   'family':[family],'latitude':lat,'longitude':lon,'facilities':[],'activities':[]}}


class LookupTests(unittest.TestCase):
    def test_name_variants_rank_before_description_only_mentions(self):
        real=record('a','Bưu điện Trung tâm Sài Gòn')
        other=record('b','Hotel Example');other['poi']['description']='Opposite Bưu điện Trung tâm Sài Gòn'
        found=retrieve_names([other,real],'Buu dien Trung tam Sai Gon')
        self.assertEqual(found[0]['poi']['fsq_place_id'],'a')
        self.assertNotIn('b',[c['poi']['fsq_place_id'] for c in found])

    def test_chain_branches_survive_typos_split_names_and_generic_words(self):
        branches={
            'Lotteria':['Lotteria - Hoàng Diệu','Lotteria Đinh Tiên Hoàng - HTV'],
            'FamilyMart':['FamilyMart - 202E Sư Vạn Hạnh','FamilyMart - Thái Văn Lung'],
            'A25':['A25 Hotel - 251 Hai Bà Trưng','A25 Premium Hotel – 20 Bùi Thị Xuân'],
            'Highlands':['Highlands Coffee – SG Centre','Highlands Coffee AQ - Mạc Đĩnh Chi'],
            'WinMart':['WinMart+ - 476 Phan Xích Long'],
            'KFC':['KFC — Nguyễn Văn Cừ','KFC Phú Mỹ Hưng - Phạm Văn Nghị'],
        }
        records=[record(name,name) for group in branches.values() for name in group]
        # Generic names that used to crowd chain branches out of the shortlist.
        records+=[record(f'noise{i}',name) for i,name in enumerate((
            'Khách sạn Amy','Khách sạn Lâm','Súp Cua Hạnh - Thống Nhất','Hương Xưa Mart',
            'Làng Cá Sấu Sài Gòn','Thảo Cầm Viên Sài Gòn','SGH Mini Mart - Lê Lợi'))]
        for query,group in (('Lotterria','Lotteria'),('Loteria','Lotteria'),('Famly Mart','FamilyMart'),
                            ('cửa hàng Family Mart','FamilyMart'),('ks A 25','A25'),('khách sạn A25','A25'),
                            ('highland cofee','Highlands'),('Win Mart Plus','WinMart'),('K.F.C','KFC'),
                            ('KFC Sài Gòn','KFC'),('cửa hàng KFC','KFC')):
            with self.subTest(query=query):
                found=[c['poi']['fsq_place_id'] for c in retrieve_names(records,query,limit=len(branches[group]))]
                self.assertCountEqual(found,branches[group])

    def test_full_name_outranks_branch_head_and_location_picks_branch(self):
        records=[record('head','Khách sạn Viễn Đông - Chợ Lớn'),record('full','Khách sạn Viễn Đông')]
        self.assertEqual(retrieve_names(records,'Khách sạn Viễn Đông')[0]['poi']['fsq_place_id'],'full')
        branches=[record('a','Circle K - 1 Lê Lợi'),record('b','Circle K - 2 Hai Bà Trưng')]
        branches[0]['poi']['address']='1 Lê Lợi, Phường Sài Gòn';branches[1]['poi']['address']='2 Hai Bà Trưng'
        found=retrieve_names(branches,'Circle K',location_hint='Lê Lợi')
        self.assertEqual(found[0]['poi']['fsq_place_id'],'a')

    def test_location_conflict_checks_street_city_and_house_number(self):
        poi={'canonical_name':'Dinh Độc Lập','address':'135 Nam Kỳ Khởi Nghĩa, Phường Bến Thành, Thành phố Hồ Chí Minh'}
        for hint,conflict in (('135–137 Lý Tự Trọng',True),('Hà Nội',True),('9000 đường Vân Thạch Lam',True),
                              ('Nam Kỳ Khởi Nghĩa',False),('135 Nam Kỳ Khởi Nghĩa',False),
                              ('99 Nam Kỳ Khởi Nghĩa',True),('Sài Gòn',False),('TP.HCM',False),
                              ('Phường Bến Thành',False),('Quận 1',False),('gần chợ Bến Thành',False)):
            with self.subTest(hint=hint):
                self.assertEqual(location_conflict(poi,hint),conflict)
        branch={'canonical_name':'Highlands Coffee - The Manor','address':'91 Nguyễn Hữu Cảnh'}
        self.assertFalse(location_conflict(branch,'The Manor'))

    def test_code_removes_ids_that_conflict_with_location_hint(self):
        records=[record('a','Dinh Độc Lập'),record('b','Chuỗi X - Lê Lợi'),record('c','Chuỗi X - Hàm Nghi')]
        records[0]['poi']['address']='135 Nam Kỳ Khởi Nghĩa'
        records[1]['poi']['address']='10 Lê Lợi';records[2]['poi']['address']='5 Hàm Nghi'
        async def caller(prompt,payload):
            data=json.loads(payload)
            return {'poi_ids':[c['_id'] for c in data['candidates'] if c['_id']!='zzz'][:2] if 'Chuỗi' in data['query']
                    else ['a'],'reason':'Khớp tên.'}
        from .resolver import lookup_places
        result,matches,_=asyncio.run(lookup_places('Dinh Độc Lập',records,caller,location_hint='135 Lý Tự Trọng'))
        self.assertEqual((result.status,matches),('not_found',[]))
        result,matches,_=asyncio.run(lookup_places('Chuỗi X',records,caller,location_hint='Lê Lợi'))
        self.assertEqual((result.status,[p['fsq_place_id'] for p in matches]),('matched',['b']))
        result,_,_=asyncio.run(lookup_places('Dinh Độc Lập',records,caller,location_hint='Nam Kỳ Khởi Nghĩa'))
        self.assertEqual(result.status,'matched')

    def test_name_coverage_tolerates_typos_but_needs_the_chain_head(self):
        names=('Lotus Saigon Hotel','Lotus Airport Hotel Saigon','Forte — Lê Lai','Chùa Vĩnh Nghiêm',
               'Silver Creek City Resort','Silverland Min Hotel','CityHouse VIBE City Oasis','Khách sạn Lệ Ái')
        records=[record(str(i),name) for i,name in enumerate(names)]
        def flags(query):
            return {c['poi']['canonical_name']:(c['covers'],c['mutual'],c['exact'])
                    for c in retrieve_names(records,query)}
        lotos=flags('Lotos Hotel')
        self.assertTrue(lotos['Lotus Saigon Hotel'][0] and lotos['Lotus Airport Hotel Saigon'][0])
        self.assertTrue(flags('Silverlan')['Silverland Min Hotel'][0])
        self.assertFalse(flags('Silverlan').get('Silver Creek City Resort',(False,))[0])
        self.assertTrue(flags('City House')['CityHouse VIBE City Oasis'][0])
        self.assertFalse(flags('Chùa Huê Nghiêm').get('Chùa Vĩnh Nghiêm',(False,))[0])
        self.assertFalse(flags('le ai').get('Forte — Lê Lai',(False,))[0])       # a street is not a brand
        self.assertEqual(flags('kahch san le ai')['Khách sạn Lệ Ái'],(True,True,False))
        self.assertEqual(flags('Khách sạn Lệ Ái')['Khách sạn Lệ Ái'],(True,True,True))

    def test_name_check_overrules_only_an_empty_choice(self):
        from .resolver import lookup_places
        from .tour_guide import TourChoice
        records=[record('a','Lotus Saigon Hotel'),record('b','Lotus Airport Hotel Saigon'),
                 record('c','Thăng Long Kim Hotel'),record('d','Khách sạn Lệ Ái')]
        records[0]['poi']['address']='120 Cách Mạng Tháng Tám';records[1]['poi']['address']='1D Bạch Đằng'
        def answer(ids):
            async def caller(*args):return {'poi_ids':ids,'reason':'r'}
            return caller
        run=lambda q,ids,hint=None:asyncio.run(lookup_places(q,records,answer(ids),location_hint=hint,
                                                             output_type=TourChoice,name_check=True))
        result,matches,_=run('Lotos Hotel',[])
        self.assertEqual((result.status,sorted(p['fsq_place_id'] for p in matches)),('ambiguous',['a','b']))
        result,matches,_=run('Lotos Hotel',[],'Bạch Đằng')                     # location filter still applies
        self.assertEqual((result.status,[p['fsq_place_id'] for p in matches]),('matched',['b']))
        self.assertEqual(run('kahch san le ai',[])[0].poi_ids,['d'])           # one candidate, nothing extra
        self.assertEqual(run('Hoàng thành Thăng Long',[])[0].status,'not_found')  # covers nothing
        self.assertEqual(run('Lotos Hotel',['a'])[0].poi_ids,['a'])           # a model choice stands
        result,_,_=asyncio.run(lookup_places('Lotos Hotel',records,answer([]),output_type=TourChoice))
        self.assertEqual(result.status,'not_found')                            # off unless enabled

    def test_coordinates_are_copied_from_database_not_model(self):
        async def caller(prompt,payload):
            candidate=json.loads(payload)['candidates'][0]
            self.assertNotIn('latitude',candidate)
            return {'poi_ids':['a'],'reason':'The name identifies this record.'}
        resolved=asyncio.run(resolve_place('Anchor',[record('a','Anchor')],caller))
        self.assertEqual((resolved['latitude'],resolved['longitude']),(10.7731,106.7037))

    def test_empty_candidates_do_not_call_model(self):
        async def caller(*args):raise AssertionError('No candidates means no model call')
        with self.assertRaises(PlaceLookupError) as raised:asyncio.run(resolve_place('Missing',[],caller))
        self.assertEqual(raised.exception.status,'not_found')
        self.assertIn('Không có địa điểm',raised.exception.user_message)

    def test_zero_or_several_ids_mean_not_identified(self):
        records=[record('a','Chùa Bà Thiên Hậu'),record('b','Chùa Bà Đen'),record('c','Chùa Bà Chiểu')]
        for ids,status in ([],'not_found'),(['a','b','c'],'ambiguous'),(['a','b'],'ambiguous'):
            async def caller(*args,ids=ids):return {'poi_ids':ids,'reason':'Tên chung.'}
            with self.subTest(ids=ids),self.assertRaises(PlaceLookupError) as raised:
                asyncio.run(resolve_place('Chùa Bà',records,caller))
            self.assertEqual(raised.exception.status,status)
            self.assertEqual([m['poi_id'] for m in raised.exception.matches],ids)
            if ids:self.assertIn('Có thể bạn muốn: Chùa Bà Thiên Hậu',raised.exception.user_message)

    def test_more_than_three_ids_or_repeats_are_invalid(self):
        records=[record(i,'Chùa Bà '+i) for i in 'abcd']
        for ids in (['a','b','c','d'],['a','a']):
            async def caller(*args,ids=ids):return {'poi_ids':ids,'reason':'Tên chung.'}
            with self.subTest(ids=ids),self.assertRaises(ValueError) as raised:
                asyncio.run(resolve_place('Chùa Bà',records,caller))
            self.assertNotIsInstance(raised.exception,PlaceLookupError)

    def test_missing_coordinates_stop(self):
        async def caller(*args):return {'poi_ids':['a'],'reason':'Exact name.'}
        with self.assertRaises(PlaceLookupError) as raised:
            asyncio.run(resolve_place('Anchor',[record('a','Anchor',lat=None)],caller))
        self.assertEqual(raised.exception.status,'missing_coordinates')

    def test_invented_id_is_rejected(self):
        async def caller(*args):return {'poi_ids':['invented'],'reason':'Claimed match'}
        with self.assertRaisesRegex(ValueError,'invented'):
            asyncio.run(resolve_place('Anchor',[record('a','Anchor')],caller))

    def test_recommendation_continues_with_verified_anchor_radius(self):
        from ..recommendation import pipeline
        from ..recommendation.planner.family_selector import FamilyRequest
        anchor=record('anchor','Test Anchor')
        near=record('near','Nearby Cafe',lat=10.7741,family='food_drink')
        far=record('far','Far Cafe',lat=10.85,family='food_drink')
        context={'city':'Ho Chi Minh City'}
        async def planner(*args):
            return {'families':['food_drink'],'search_query':'cafe','requested_count':1,
                    'location':{'mode':'near_place','city':'Ho Chi Minh City','landmark':'Test Anchor'},
                    'criteria':[],'cost':None,'time':None,'well_known':False}
        async def identity(*args):return {'poi_ids':['anchor'],'reason':'Exact name'}
        def retrieve(pool,*args,**kwargs):
            self.assertEqual([r['poi']['fsq_place_id'] for r in pool],['near'])
            return [{'poi':near['poi'],'scores':{}}]
        with patch.object(pipeline,'retrieve',side_effect=retrieve):
            result=asyncio.run(pipeline.recommend(FamilyRequest(request='Cafe near Test Anchor'),
                [anchor,near,far],planner,None,geo_context=context,landmark_caller=identity))
        self.assertEqual(result['geography']['anchor_poi_id'],'anchor')
        self.assertEqual(result['geography']['radius_m'],3000)
        self.assertEqual(result['pois'][0]['fsq_place_id'],'near')
        self.assertEqual(context,{'city':'Ho Chi Minh City'})

    def test_failure_message_reaches_answer_without_composer_call(self):
        from ..orchestrator.pipeline import run
        from ..orchestrator.orchestrator import RoutingInput
        async def router(*args):return {'status':'route','tasks':[{'agent':'recommendation','request':'Near missing anchor'}],'message':None}
        async def handler(*args):raise PlaceLookupError('Missing Anchor','not_found')
        async def composer(*args):raise AssertionError('Failed anchor must not trigger Composer')
        result=asyncio.run(run(RoutingInput(query='Gợi ý quán gần Missing Anchor'),router,{'recommendation':handler},composer))
        self.assertEqual(result['task_results'][0]['status'],'failed')
        self.assertIn('Missing Anchor',result['answer'])
        self.assertIn('Không có địa điểm',result['answer'])


if __name__=='__main__':unittest.main()
