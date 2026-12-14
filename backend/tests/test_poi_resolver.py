import json
import unittest
from unittest.mock import AsyncMock, Mock, patch

from travel_agent.planning.pipeline import resolve_named_places
from travel_agent.planning.spec.parser import validate_places
from travel_agent.shared.poi_resolver.batch import resolve_many
from travel_agent.shared.poi_resolver.schema import PlaceTarget
from travel_agent.shared.gemini_pacing import wait_for_key


def repository():
    def lookup(targets):
        return [[{'_id':str(i), 'canonical_name':target.name,
                  'address':target.address_hint or '1 Lê Lợi'}] for i, target in enumerate(targets)]
    return Mock(lookup_many=Mock(side_effect=lookup))


async def identify(_, payload, **kwargs):
    return {'results':[{'ref':row['ref'],'poi_ids':[row['candidates'][0]['_id']], 'reason':'Khớp tên'}
                       for row in reversed(json.loads(payload)['lookups'])]}


class SharedLookupTests(unittest.IsolatedAsyncioTestCase):
    async def test_lookup_scopes_ids_and_deduplicates(self):
        targets = [PlaceTarget(name='Morico', address_hint=s) for s in ['30 Lê Lợi','92 Nguyễn Hữu Cảnh']]
        caller = AsyncMock(side_effect=identify)
        result = await resolve_many(repository(),targets+targets,caller,'')
        self.assertEqual(caller.await_count,1)
        self.assertEqual([result[t][0].poi_ids for t in targets],[['0'],['1']])

    async def test_reject_an_id_from_another_lookup(self):
        targets = [PlaceTarget(name=name) for name in ('Chợ Bến Thành','Dinh Độc Lập')]
        async def wrong(prompt, payload):
            result = await identify(prompt, payload)
            result['results'][0]['poi_ids'] = ['p1_1']
            return result
        with self.assertRaisesRegex(ValueError, 'outside'):
            await resolve_many(repository(),targets,wrong,'')

    async def test_no_gemini_when_empty_or_no_candidates(self):
        caller = AsyncMock()
        repo = repository()
        self.assertEqual(await resolve_many(repo,[],caller,''),{})
        repo.lookup_many.assert_not_called()
        repo.lookup_many.side_effect = None
        repo.lookup_many.return_value = [[]]
        target = PlaceTarget(name='Điểm hư cấu')
        result = await resolve_many(repo,[target],caller,'')
        self.assertEqual(result[target][0].status,'not_found')
        caller.assert_not_awaited()

    async def test_eleven_places_split_into_two_calls(self):
        caller = AsyncMock(side_effect=identify)
        targets = [PlaceTarget(name=f'Khách sạn Hướng Dương {i}') for i in range(11)]
        result = await resolve_many(repository(),targets,caller,'')
        self.assertEqual(len(result),11)
        self.assertEqual(caller.await_count,2)

    async def test_planning_mix_existing_and_new(self):
        req = {'kind':'hard','template':'order','params':{'first':'ref_1','second':'place_1'}}
        spec = {'requirements':[req]}
        self.assertTrue(validate_places({},spec))
        self.assertEqual(validate_places({'named_places':{'place_1':{'name':'Chợ Bến Thành'}}},spec),[])
        repo = repository()
        llm = Mock(json=AsyncMock(side_effect=identify))
        bound, pois, questions, _ = await resolve_named_places(repo,spec,{'ref_1':{}},llm,'',None)
        self.assertFalse(questions)
        self.assertEqual(bound,{'place_1':['0']})
        self.assertEqual(pois[0]['canonical_name'],'Chợ Bến Thành')
        self.assertEqual(len(repo.lookup_many.call_args.args[0]),1)

    async def test_pace_shared_key_only(self):
        from travel_agent.shared import gemini_pacing
        with patch.object(gemini_pacing,'_last_request',{}), patch.object(gemini_pacing,'time') as clock, \
                patch.object(gemini_pacing.asyncio,'sleep',new_callable=AsyncMock) as sleep:
            clock.monotonic.side_effect = [0,1,2,7]
            await wait_for_key('one')
            await wait_for_key('two')
            await wait_for_key('one')
            sleep.assert_awaited_once_with(5.0)

    async def test_address_scope_kept_separate_from_verified_boundaries(self):
        caller = AsyncMock(side_effect=identify)
        target = PlaceTarget(name='Quán Sen', address_hint='12 Lê Lợi',
                             district='Quận 1', ward='Phường Sài Gòn', city='TP.HCM')
        await resolve_many(repository(), [target], caller, 'Quán Sen ở đâu?')
        row = json.loads(caller.await_args.args[1])['lookups'][0]
        self.assertEqual(row['location_hint'], '12 Lê Lợi')
        self.assertEqual(row['verified_area'], {'ward':'Phường Sài Gòn',
                                               'district':'Quận 1', 'city':'TP.HCM'})

    async def test_retry_one_bad_batch_without_retrieving_again(self):
        repo = repository()
        responses = iter([{'results':[]}, None])
        async def repair(prompt, payload):
            result = next(responses)
            return result if result is not None else await identify(prompt, payload)
        target = PlaceTarget(name='Bưu điện')
        result = await resolve_many(repo, [target], repair, '')
        self.assertEqual(result[target][0].status, 'matched')
        repo.lookup_many.assert_called_once()

    async def test_area_alone_does_not_pick_one_of_two_branches(self):
        repo = repository()
        repo.lookup_many.side_effect = None
        repo.lookup_many.return_value = [[
            {'_id':'1', 'canonical_name':'Cafe X – A', 'category':'coffee_shop', 'address':'12 Lê Lợi, Phường Y'},
            {'_id':'2', 'canonical_name':'Cafe X B - C', 'category':'coffee_shop', 'address':'20 Hàm Nghi'},
        ]]
        target = PlaceTarget(name='Cafe X', ward='Phường Y')
        choices = await resolve_many(repo, [target], identify, 'Cafe X ở phường Y')
        self.assertEqual(choices[target][0].status, 'ambiguous')
        specific = PlaceTarget(name='Cafe X', ward='Phường Y', address_hint='12 Lê Lợi')
        choices = await resolve_many(repo, [specific], identify, 'Cafe X 12 Lê Lợi')
        self.assertEqual(choices[specific][0].status, 'matched')

    def test_only_transfer_areas_immediately_after_anchor(self):
        from travel_agent.recommendation.label_search import _scope_landmark
        from travel_agent.recommendation.planner.label_planner import SearchLocation
        location = SearchLocation(mode='near_place', ward='Phường Y', district='Quận Z',
                                  city=None, landmark=PlaceTarget(name='Cafe X'), radius_m=500)
        fixed = _scope_landmark(location, 'Quán ăn quanh Cafe X ở Phường Y, Quận Z.')
        self.assertIsNone(fixed.ward)
        self.assertEqual(fixed.landmark.district, 'Quận Z')
        self.assertEqual(fixed.radius_m, 500)
        self.assertIs(_scope_landmark(location, 'Quán ở Phường Y, Quận Z gần Cafe X'), location)
