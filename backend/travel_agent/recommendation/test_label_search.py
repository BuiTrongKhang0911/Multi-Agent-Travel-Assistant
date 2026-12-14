"""Exercise the label-first route, runtime tag reuse, and ticket/room price filters."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from tests.poi_fixture import MemoryLabelRepository
from travel_agent.planning.kb.store import Store
from travel_agent.shared.labels import tagging as labels

from .planner.family_selector import FamilyRequest
from .planner.label_planner import LabelSearchPlan
from .label_search import LabelCatalogue, recommend_by_labels
from ..orchestrator import execution


def place(identity, role, category, *, costs=(), **fields):
    return {'poi': {'fsq_place_id': identity, 'canonical_name': identity, 'planning_role': role,
                    'category': category, 'costs': list(costs), **fields}}


def price(kind, amount, **fields):
    return {'type': kind, 'amount': amount, 'currency_code': 'VND', **fields}


def search(target, expenses, **flt):
    return {'target': target, 'requested_count': 3, 'count_explicit': True, 'filter': flt,
            'cost': {'max_amount': expenses}}


class LabelSearchTests(unittest.TestCase):
    def test_area_alias_uses_polygon_and_typo_suggests_without_selecting(self):
        records = [place('inside', 'lodging', 'hotel', costs=[price('room', 400_000)],
                         latitude=10.7731, longitude=106.7037),
                   place('outside', 'lodging', 'hotel', costs=[price('room', 400_000)],
                         latitude=10.7951, longitude=106.7220)]
        plan = {'searches': [
            {'target': 'hotel', 'filter': {}, 'location': {'mode': 'named_area', 'district': 'Quận Nhất'}},
            {'target': 'hotel', 'filter': {}, 'location': {'mode': 'named_area', 'ward': 'Phường Bến Thah'}},
        ]}
        with TemporaryDirectory() as tmp:
            planner = AsyncMock(return_value=plan)
            result = asyncio.run(recommend_by_labels(FamilyRequest(request='Gợi ý khách sạn'),
                LabelCatalogue(records), planner, None))
        district, typo = result['search_results']
        self.assertEqual([poi['fsq_place_id'] for poi in district['pois']], ['inside'])
        self.assertEqual(district['geography']['basis'], 'administrative_polygon')
        self.assertEqual(district['geography']['areas'][0]['name'], 'Quận 1')
        self.assertEqual(typo['status'], 'needs_clarification')
        self.assertFalse(typo['pois'])
        self.assertIn('Phường Bến Thành', typo['geography']['unresolved_area']['suggestions'])
        self.assertIn('Phường Bến Thành', result['answer'])
        planner.assert_awaited_once()

    def test_target_prices_match_the_actual_item(self):
        records = [
            place('Café phù hợp', 'food', 'cafe', costs=[price('food_item', n) for n in (50_000, 90_000, 120_000)]
                  + [price('service', 900_000)]),
            place('Café có một món rẻ', 'food', 'cafe', costs=[price('food_item', n) for n in (20_000, 130_000, 150_000)]),
            place('Khách sạn phù hợp', 'lodging', 'hotel', costs=[
                price('room', 400_000, room={'capacity_adults': 2, 'labels': [{'tag': 'bua_sang', 'relation': 'D'}]})]),
            place('Khách sạn tách tiện ích', 'lodging', 'hotel', costs=[
                price('room', 300_000, room={'capacity_adults': 2}),
                price('room', 650_000, room={'capacity_adults': 2, 'labels': [{'tag': 'bua_sang', 'relation': 'D'}]})]),
            place('Công viên có đúng vé', 'sightseeing', 'park', labels=[{'tag': 'cong_vien_nuoc', 'relation': 'D'}], costs=[
                price('entrance', 60_000, variant='khu_kho', covers=['khu_kho']),
                price('entrance', 90_000, variant='combo_2_khu', covers=['khu_kho', 'khu_nuoc']),
                price('entrance', 100_000, variant='combo_2_khu', covers=['khu_kho', 'khu_nuoc'])]),
            place('Công viên có vé rẻ sai khu', 'sightseeing', 'park', labels=[{'tag': 'cong_vien_nuoc', 'relation': 'D'}], costs=[
                price('entrance', 40_000, variant='khu_kho', covers=['khu_kho']),
                price('entrance', 50_000, variant='khu_nuoc', covers=['khu_nuoc'], audience='child'),
                price('entrance', 150_000, variant='khu_nuoc', covers=['khu_nuoc'])]),
            place('Công viên hết hạn vé', 'sightseeing', 'park', labels=[{'tag': 'cong_vien_nuoc', 'relation': 'D'}], costs=[
                price('entrance', 30_000, variant='khu_nuoc', covers=['khu_nuoc'], valid_to='2026-12-01')]),
        ]
        plan = {'searches': [search('meal', 100_000, tags=['quan_ca_phe']),
                             search('hotel', 500_000, tags=['bua_sang']),
                             search('sight', 100_000, tags=['cong_vien_nuoc']),
                             {'target': 'sight', 'requested_count': 1, 'filter': {'tags': ['cong_vien_nuoc']},
                              'cost': {'exact_amount': 100_000}}]}
        with TemporaryDirectory() as tmp:
            catalogue = LabelCatalogue(records)
            result = asyncio.run(recommend_by_labels(FamilyRequest(request='Gợi ý ba loại địa điểm'), catalogue,
                AsyncMock(return_value=plan), None, geo_context={'current_time': '2026-12-04T10:00:00+07:00'}))
        groups = result['search_results']
        self.assertEqual([[poi['canonical_name'] for poi in group['pois']] for group in groups],
                         [['Café phù hợp'], ['Khách sạn phù hợp'], ['Công viên có đúng vé'], ['Công viên có đúng vé']])
        self.assertEqual([group['pois'][0]['matched_price']['amount'] for group in groups],
                         [90_000, 400_000, 90_000, 100_000])
        self.assertEqual(groups[2]['pois'][0]['matched_price']['variant'], 'combo_2_khu')
        self.assertEqual([option['amount'] for option in groups[2]['pois'][0]['eligible_ticket_options']], [90_000, 100_000])
        self.assertIn('1/3 địa điểm', result['answer'])

    def test_runtime_labels_cover_the_target_catalogue_before_geography_and_are_reused(self):
        records = [
            place('inside', 'food', 'cafe', latitude=10.772, longitude=106.699,
                  description='Có ổ cắm tại bàn.'),
            place('outside', 'food', 'cafe', latitude=10.84, longitude=106.67,
                  description='Có ổ cắm tại bàn.'),
            place('hotel', 'lodging', 'hotel', description='Có ổ cắm tại bàn.'),
        ]
        class Labeler:
            seen = []

            async def json(self, prompt, payload, *, purpose, temperature):
                places = json.loads(payload)['places']
                self.seen.append([item['_id'] for item in places])
                if purpose.startswith('label_new_tag'):
                    return {'labels': [{'_id': item['_id'], 'relation': 'D', 'evidence': 'ổ cắm tại bàn'} for item in places]}
                return {'checks': [{'_id': item['_id'], 'agree': True} for item in places]}

        request = FamilyRequest(request='Gợi ý quán cà phê có ổ cắm ở Quận 1')
        plan = {'searches': [{'target': 'meal', 'requested_count': 1, 'filter': {'tags': ['quan_ca_phe', 'o_cam_tai_ban'],
            'new_tags': [{'key': 'o_cam_tai_ban', 'name_vi': 'ổ cắm tại bàn', 'vi': ['có ổ cắm tại bàn'], 'definition': 'Có ổ cắm ở chỗ ngồi.'}]},
            'location': {'mode': 'named_area', 'district': 'Quận 1'}}]}
        repository = MemoryLabelRepository()
        labeler = Labeler()
        db = Store(records, label_repository=repository)
        rec = LabelCatalogue(records, label_repository=repository)
        tag = plan['searches'][0]['filter']['new_tags'][0]

        async def evaluate():
            await asyncio.gather(
                labels.ensure_tag(db, labeler, 'meal', tag),
                recommend_by_labels(request, rec, AsyncMock(return_value=plan), labeler),
            )
            async def reuse(_prompt, payload):
                known = json.loads(payload)['known_tags']['meal']['o_cam_tai_ban']
                self.assertEqual(known['name_vi'], 'ổ cắm tại bàn')
                self.assertEqual(known['definition'], tag['definition'])
                search = {**plan['searches'][0], 'filter': {'tags': ['quan_ca_phe', tag['key']]}}
                return {'searches': [search]}

            return await recommend_by_labels(request, rec, reuse, labeler)

        result = asyncio.run(evaluate())
        self.assertEqual(labeler.seen, [['inside', 'outside'], ['inside', 'outside']])
        self.assertEqual(db.pois['outside'].labels['o_cam_tai_ban'], 'D')
        self.assertEqual([poi['fsq_place_id'] for poi in result['pois']], ['inside'])

    def test_main_handler_sends_pois_and_all_passing_tickets_directly_to_narrator(self):
        records = [place('Nhà trưng bày mẫu', 'sightseeing', 'museum',
                         labels=[{'tag': 'bao_tang', 'relation': 'D'}], costs=[
                             price('entrance', 100_000, variant='khu_nuoc', covers=['khu_nuoc']),
                             price('entrance', 200_000, variant='khu_kho', covers=['khu_kho']),
                             price('entrance', 300_000, variant='combo_2_khu', covers=['khu_nuoc', 'khu_kho'])])]
        plan = {'searches': [{'target': 'sight', 'filter': {'tags': ['bao_tang']}, 'cost': {'max_amount': 250_000}}]}
        seen = []

        def make_caller(*, name='router', **kwargs):
            async def call(_prompt, payload):
                seen.append(name)
                if name == 'router':
                    return {'status': 'route', 'tasks': [{'agent': 'recommendation', 'request': json.loads(payload)['query']}]}
                if name == 'recommendation_search_planner':
                    return LabelSearchPlan.model_validate(plan)
                if name == 'recommendation_narration':
                    task = json.loads(payload)['tasks'][0]
                    self.assertEqual(len(task['pois']), 1)
                    poi = task['pois'][0]
                    self.assertEqual([p['amount'] for p in poi['eligible_ticket_options']], [100_000, 200_000])
                    self.assertEqual([p['amount'] for p in poi['costs']], [100_000, 200_000])
                    return {'sections': [{'task_id': task['task_id'], 'note': 'Tìm được 1/5 địa điểm.',
                                         'items': [{'poi_id': task['selected_ids'][0], 'description': 'Một nhà trưng bày.'}]}]}
                self.fail(f'Unexpected model call: {name}')
            return call

        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            args = SimpleNamespace(provider='gemini', env_file=None, quiet=True, resume=False,
                                   default_radius_m=3000)
            with patch.object(execution, 'SdkCaller', side_effect=make_caller), \
                 patch.object(execution.asyncio, 'sleep', new=AsyncMock()), patch('builtins.print'):
                asyncio.run(execution.execute(args, records, [{'case_id': 'c', 'query': 'Gợi ý bảo tàng'}], out))
            saved = json.loads((out / 'c/result.json').read_bytes())
        self.assertEqual(seen, ['router', 'recommendation_search_planner', 'recommendation_narration'])
        self.assertEqual(saved['status'], 'completed')
        self.assertIn('100,000 VND/vé người lớn', saved['result']['answer'])
        self.assertIn('200,000 VND/vé người lớn', saved['result']['answer'])
        self.assertIn('Một nhà trưng bày.', saved['result']['answer'])
        self.assertNotIn('300,000', saved['result']['answer'])
        self.assertNotIn('1/5', saved['result']['answer'])
        self.assertEqual(saved['result']['task_results'][0]['result']['pois'][0]['fsq_place_id'], 'Nhà trưng bày mẫu')

    def test_rating_selection_applies_room_filters_before_top_k(self):
        breakfast = [{'tag': 'bua_sang', 'relation': 'D'}]
        excluded = [{'tag': 'ban_cong', 'relation': 'D'}, *breakfast]
        good = price('room', 500_000, room={'capacity_adults': 3, 'labels': breakfast})
        too_small = price('room', 400_000, room={'capacity_adults': 2, 'labels': breakfast})
        too_expensive = price('room', 900_000, room={'capacity_adults': 3, 'labels': breakfast})
        balcony = price('room', 450_000, room={'capacity_adults': 3, 'labels': excluded})
        def rating(score):
            return [{'source': 'Google Maps', 'score': score, 'scale': 5, 'review_count': 60}]

        records = [place(f'h{i}', 'lodging', 'hotel', costs=[good, balcony],
                         star_rating={'value': 4}, rating=rating(3 + i / 10)) for i in range(8)]
        records += [place('split', 'lodging', 'hotel', costs=[too_small, too_expensive],
                          star_rating={'value': 4}, rating=rating(5)),
                    place('unknown_star', 'lodging', 'hotel', costs=[good], rating=rating(5))]
        hotel = {**search('hotel', 600_000, tags=['bua_sang'], exclude_tags=['ban_cong']),
                 'hotel_star': {'min': 4}, 'room_capacity_min': 3}
        with TemporaryDirectory() as tmp:
            result = asyncio.run(recommend_by_labels(FamilyRequest(request='Gợi ý 3 khách sạn'),
                LabelCatalogue(records), AsyncMock(return_value={'searches': [hotel]}), None))
        group = result['search_results'][0]
        self.assertEqual(group['candidate_count'], 8)
        self.assertEqual(group['selection_mode'], 'rating')
        self.assertEqual([p['fsq_place_id'] for p in group['pois']], ['h7', 'h6', 'h5'])
        self.assertTrue(all(p['costs'] == [good] for p in group['pois']))
