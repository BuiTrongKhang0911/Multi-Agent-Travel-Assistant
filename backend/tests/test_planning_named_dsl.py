"""Contract tests for Planning's live DSL and its compatibility with saved requests."""
import json
from copy import deepcopy
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock

from travel_agent.planning.kb.store import Store
from travel_agent.planning.pipeline import resolve_named_places
from travel_agent.planning.llm import LLMFormatError
from travel_agent.planning.spec import parser, model


CLAUSE = 'Chỉ ghé điểm vừa gợi ý và Bảo tàng A.'
CONTEXT = {'ref_1': {'poi':{'canonical_name':'Công viên B', 'planning_role':'sightseeing'}}}


def exclusive():
    spec = model.empty_spec()
    spec['named_places'] = {'place_1':{'name':'Bảo tàng A'}}
    for i, name in enumerate(('ref_1','place_1'), 1):
        spec['requirements'].append(dict(id=f'r{i}', kind='hard', priority=2, template='visit',
                                    params=dict(target='sight', name=name), source_text=CLAUSE))
    spec['requirements'].append(dict(id='r3', kind='hard', priority=2, template='only',
        params=dict(target='sight', filter=dict(names=['ref_1','place_1'], match='any')), source_text=CLAUSE))
    return spec


class PlanningKeys(IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = Store([])

    async def parse(self, *answers):
        self.llm = Mock(json=AsyncMock(side_effect=list(answers)))
        return await parser.parse(CLAUSE, self.store, self.llm, named_lookup=True,
                                  linked_context=CONTEXT, prepared_references=True)

    async def test_mixed_list_round_trip(self):
        spec, attempts = await self.parse(exclusive())
        self.assertEqual(len(attempts),1)
        self.assertEqual(spec['requirements'][-1]['params']['filter']['names'],['ref_1','place_1'])
        self.assertNotIn('linked_sight_lock',self.llm.json.await_args.args[0])

    async def test_ref_only_restriction_on_mixed_list_requires_repair(self):
        invalid = exclusive()
        invalid['requirements'][-1]['params']['filter']['names'] = ['ref_1']
        _, attempts = await self.parse(invalid,exclusive())
        self.assertIn('covering all visits',str(attempts[0]['errors']))

    async def test_legacy_lock_cannot_override_mixed_visits(self):
        invalid = exclusive()
        invalid['linked_sight_lock'] = {'refs':['ref_1'],'source_text':CLAUSE}
        _, attempts = await self.parse(invalid,exclusive())
        self.assertIn('instead of linked_sight_lock',str(attempts[0]['errors']))

    async def test_address_object_in_visit_gets_feedback(self):
        invalid = exclusive()
        invalid['requirements'][1]['params']['name'] = {'name':'Bảo tàng A'}
        _, attempts = await self.parse(invalid,exclusive())
        self.assertIn('params.name',str(attempts[0]['errors']))

    async def test_named_visit_moves_ward_into_lookup(self):
        message = 'Ghé Bảo tàng A ở phường Sài Gòn.'
        raw = model.empty_spec()
        raw['named_places'] = {'place_1': {'name': 'Bảo tàng A'}}
        raw['requirements'] = [dict(id='r1', kind='hard', priority=2, template='visit',
                                    params={'target': 'sight', 'name': 'place_1',
                                            'filter': {'area': {'level': 'ward', 'name': 'phường Sài Gòn'}}},
                                    source_text=message)]
        llm = Mock(json=AsyncMock(return_value=raw))
        spec, attempts = await parser.parse(message, self.store, llm, named_lookup=True)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(spec['named_places']['place_1']['ward'], 'phường Sài Gòn')

        wrong_slot = deepcopy(raw)
        wrong_slot['named_places']['place_1'] = {'name': 'Bảo tàng A', 'district': 'Sài Gòn'}
        llm = Mock(json=AsyncMock(return_value=wrong_slot))
        spec, attempts = await parser.parse(message, self.store, llm, named_lookup=True)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(spec['named_places']['place_1']['ward'], 'Sài Gòn')
        self.assertIsNone(spec['named_places']['place_1']['district'])


    def test_duplicate_daily_end_is_removed_only_for_full_scope(self):
        spec = model.empty_spec()
        quote = 'Về trước 20:30'
        spec['core'].update(days=2, day_end='20:30')
        spec['core_source_texts'] = [quote]
        requirement = {'id': 'r1', 'kind': 'hard', 'template': 'day_window', 'source_text': quote,
                       'params': {'days': [1], 'return_before': '20:30'}}
        spec['requirements'] = [requirement]
        model.remove_duplicate_day_bounds(spec)
        self.assertEqual(spec['core']['day_end'], '20:30')
        requirement['params']['days'] = [1, 2]
        model.remove_duplicate_day_bounds(spec)
        self.assertIsNone(spec['core']['day_end'])

    def test_single_turn_uses_consistent_schema(self):
        prompt = parser.system_prompt(self.store,named_lookup=True)
        self.assertNotIn('Hội thoại nhiều lượt',prompt)
        self.assertIn('Hội thoại nhiều lượt',parser.system_prompt(self.store,editing=True))
        self.assertIn('"named_places": {}',prompt)
        self.assertNotIn('name "Dinh Độc Lập"',prompt)
        self.assertNotIn('place "Chợ Bến Thành"',prompt)
        self.assertNotIn('named_places',parser.system_prompt(self.store))

    def test_alternatives_need_no_extra_visits(self):
        spec = exclusive()
        req = spec['requirements'][-1]
        req.update(template='count',source_text='Chỉ ghé một trong hai nơi.')
        req['params'].update(op='==',k=1)
        spec['requirements'] = [req]
        self.assertEqual(parser.validate_exclusive_places(spec,req['source_text']),[])

    def test_distinct_days_do_not_share_restrictions(self):
        spec = exclusive()
        reqs = spec['requirements']
        restrictions = []
        for day,visit in enumerate(reqs[:2],1):
            visit['source_text'] = f'Ngày {day} chỉ ghé điểm {day}.'
            visit['params']['day'] = day
            restriction = deepcopy(reqs[-1])
            restriction['source_text'] = visit['source_text']
            restriction['params']['filter']['names'] = [visit['params']['name']]
            restriction['params']['scope'] = {'days':[day]}
            restrictions.append(restriction)
        spec['requirements'] = reqs[:2] + restrictions
        message = ' '.join(r['source_text'] for r in restrictions)
        self.assertEqual(parser.validate_exclusive_places(spec,message),[])

    async def test_lookup_sees_only_its_own_geography(self):
        spec = exclusive()
        spec['requirements'].extend([
            dict(id='r4',kind='hard',template='near',params=dict(target='hotel',place='place_2',km=3)),
            dict(id='r5',kind='hard',template='count',params=dict(target='sight',
                 filter={'area':{'level':'district','name':'Quận 3'}},op='>=',k=1)),
        ])
        spec['named_places']['place_2'] = {'name':'Chợ B','district':'Quận 1'}
        repo = Mock(lookup_many=Mock(return_value=[
            [{'_id':'a','canonical_name':'Bảo tàng A'}],
            [{'_id':'b','canonical_name':'Chợ B'}],
        ]))
        attempts = 0

        async def choose(system,payload,**kwargs):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise LLMFormatError('invalid Unicode escape')
            self.assertIn('avoid Unicode escape sequences', system)
            rows=json.loads(payload)['lookups']
            self.assertNotIn('Quận 3',payload)
            self.assertEqual(rows[0]['itinerary_usage'],['sightseeing'])
            self.assertNotIn('verified_area',rows[0])
            self.assertEqual(rows[1]['verified_area'],{'district':'Quận 1'})
            self.assertNotIn('itinerary_usage',rows[1])
            return {'results':[{'ref':r['ref'],'poi_ids':[r['candidates'][0]['_id']],'reason':'match'}
                               for r in rows]}
        result = await resolve_named_places(repo,spec,CONTEXT,Mock(json=choose),
                                            'Ngoài ra ghé một điểm ở Quận 3.',None)
        self.assertEqual(result[0],{'place_1':['a'],'place_2':['b']})
        self.assertEqual(attempts, 2)

    async def test_pure_reference_list_does_not_need_named_places(self):
        spec=exclusive()
        spec['requirements']=spec['requirements'][::2]
        spec['requirements'][-1]['params']['filter']['names']=['ref_1']
        spec.pop('named_places')
        message='Chỉ ghé điểm vừa gợi ý.'
        for r in spec['requirements']:
            r['source_text']=message
        parsed,attempts=await parser.parse(message,self.store,Mock(json=AsyncMock(return_value=spec)),
            named_lookup=True,linked_context=CONTEXT,prepared_references=True)
        self.assertEqual(len(attempts),1)
        self.assertEqual(parsed['requirements'][0]['params']['name'],'ref_1')

    def test_explicit_number_of_linked_visits_must_be_preserved(self):
        text='Chỉ ghé đúng hai điểm vừa gợi ý.'
        context={**CONTEXT,'ref_2':{'poi':{'planning_role':'sightseeing'}}}
        spec=exclusive()
        spec.pop('named_places')
        reqs=spec['requirements']
        for r in reqs:
            r['source_text']=text
        reqs[-1]['params']['filter']['names']=['ref_1','ref_2']
        reqs[1]['params']['name']='ref_2'
        self.assertEqual(parser.validate_exclusive_places(spec,text,context),[])
        reqs.pop(1)
        self.assertTrue(parser.validate_exclusive_places(spec,text,context))

    def test_ascii_dish_key_resolves_only_when_unambiguous(self):
        def validate(dish):
            flt = {'dishes':[dish]}
            errors = []
            model._check_filter(flt, errors, 'r1', self.store, 'meal', 'Bữa tối')
            return flt['dishes'],errors
        self.assertEqual(validate('bun_bo'), (['bún bò'], []))
        self.assertTrue(validate('mon_la_abc')[1])
        self.store.dish_tags.update({'bò','bơ'})
        self.assertTrue(validate('bo')[1])
