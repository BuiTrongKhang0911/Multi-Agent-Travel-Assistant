"""Offline checks through the CLI's real task handler and response pipeline."""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

try:
    from ..orchestrator import execution
except ImportError:
    from orchestrator import execution


class TourGuideTests(unittest.TestCase):
    def test_run_linked_tour_guide_looks_up_only_the_additional_target(self):
        linked = {'_id': 'linked', 'canonical_name': 'Bưu điện Trung tâm Sài Gòn', 'planning_role': 'sightseeing'}
        additional = {'_id': 'new', 'canonical_name': 'Chợ Bến Thành', 'planning_role': 'sightseeing'}
        request = 'Thuyết minh điểm thứ hai vừa gợi ý và Chợ Bến Thành.'
        identities = []

        def create_caller(*, name='router', **_kwargs):
            async def call(_prompt, payload):
                data = json.loads(payload)
                if name == 'router':
                    return {'tasks': [{'agent': 'recommendation', 'request': 'Gợi ý hai điểm tham quan'},
                                      {'agent': 'tour_guide', 'request': request, 'source_tasks': [1]}]}
                if name == 'dependency_selection':
                    self.assertEqual(data['linked_references']['ref_2']['_id'], 'linked')
                    return {'poi_refs': ['ref_2']}
                if name == 'tour_guide_targets':
                    self.assertEqual(list(data['linked_references']), ['ref_1'])
                    self.assertNotIn('allowed_source_refs', data)
                    return {'language': 'vi', 'source_refs': ['ref_1'], 'targets': [{'name': 'Chợ Bến Thành'}]}
                if name == 'tour_guide_identity':
                    identities.append([poi['_id'] for poi in data['candidates']])
                    return {'poi_ids': ['new'], 'reason': 'Tên khớp.'}
                if name == 'tour_guide_narration':
                    self.assertNotIn('linked_context', data)
                    return {'text': data['poi']['canonical_name']}
                if name == 'response_composer':
                    return {'answer_task_ids': ['task_1', 'task_2']}
                raise AssertionError(f'Unexpected caller {name}')

            return call

        recommendation = {'answer': 'Hai điểm tham quan.', 'search_results': [{'requested_count': 2, 'pois': [
            {'fsq_place_id': 'first', 'canonical_name': 'Dinh Độc Lập'}, linked,
        ]}]}
        args = SimpleNamespace(provider='gemini', gemini_agent_keys=True, env_file=None, quiet=True,
                               resume=False, default_radius_m=3000)
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            cases = [{'case_id': 'mixed', 'query': f'Gợi ý hai điểm tham quan. {request}'}]
            with patch.object(execution, 'SdkCaller', side_effect=create_caller), \
                 patch.object(execution, 'recommend_by_labels', new=AsyncMock(return_value=recommendation)), \
                 patch('builtins.print'):
                asyncio.run(execution.execute(args, [linked, additional], cases, out))
            saved = json.loads((out / 'mixed' / 'result.json').read_text(encoding='utf-8'))

        self.assertEqual(saved['status'], 'completed')
        self.assertEqual(identities, [['new']])
        guided = saved['result']['task_results'][1]['result']
        self.assertEqual(guided['pois'], [linked, additional])
        self.assertEqual(guided['dependency_events'], [{'poi': linked}, {'poi': additional}])

    def test_split_targets_rejoin_only_into_a_stored_name(self):
        from .tour_guide import PlaceTarget, merge_split_targets
        records = [{'fsq_place_id': 'a', 'canonical_name': 'Lâm viên A – Đảo B và Chiến khu C'},
                   {'fsq_place_id': 'b', 'canonical_name': 'Nhà hàng Đất Sét - Quán Ăn Hoa Viên'},
                   {'fsq_place_id': 'c', 'canonical_name': 'Dinh X'}, {'fsq_place_id': 'd', 'canonical_name': 'Chợ Y'}]
        T = lambda name, hint=None: PlaceTarget(name=name, location_hint=hint)
        merged = merge_split_targets([T('Lâm viên A – Đảo B'), T('Chiến khu C', '9 Đường Z')], records)
        self.assertEqual([t.model_dump() for t in merged],
                         [{'name': 'Lâm viên A – Đảo B và Chiến khu C', 'address_hint': '9 Đường Z', 'ward': None, 'district': None, 'city': None}])
        merged = merge_split_targets([T('nha hang dat set', 'quan an hoa vien'), T('quan an hoa vien')], records)
        self.assertEqual([t.model_dump() for t in merged],
                         [{'name': 'nha hang dat set quan an hoa vien', 'address_hint': None, 'ward': None, 'district': None, 'city': None}])
        two = [T('Dinh X'), T('Chợ Y')]
        self.assertEqual(merge_split_targets(two, records), two)

    def test_run_tour_guide_through_execution(self):
        branches = [
            {'fsq_place_id': f'{i:02}', 'canonical_name': 'Nhà lưu niệm Hoa',
             'address': f'{i} Đường Mẫu', 'description': f'Tư liệu chi nhánh {i}.'}
            for i in range(1, 12)
        ]
        branches.append({
            'fsq_place_id': 'other', 'canonical_name': 'Khách sạn X',
            'description': 'Nằm cạnh Nhà lưu niệm Hoa.',
        })
        branches.extend([
            {'fsq_place_id': category, 'canonical_name': 'Nhà lưu niệm Hoa', 'category': category,
             'address': f'{i} Đường Ngoài Phạm Vi'}
            for i, category in enumerate(('convenience_store', 'convenience_food_store'), 1)
        ])
        scenarios = (
            ('matched', 'Nhà lưu niệm Hoa', '11 Đường Mẫu', ['11']),
            ('ambiguous', 'Nhà lưu niệm Hoa', None, [f'{i:02}' for i in range(1, 12)]),
            ('rejected', 'Nhà lưu niệm Hoa', '99 Đường Mẫu', []),
            ('empty', 'ZZZZZZZ', None, []),
            ('invalid_id', 'Nhà lưu niệm Hoa', None, ['other']),
        )
        cases = []
        callers = {}
        for case_id, name, hint, ids in scenarios:
            request = f'Kể lịch sử {name}' + (f' ở {hint}' if hint else '')
            cases.append({'case_id': case_id, 'query': request, 'context': {}})

        def create_caller(*, name='router', **kwargs):
            async def call(prompt, payload):
                data = json.loads(payload)
                request = data.get('request', data.get('query'))
                current = cases[len(callers['router'].await_args_list) - 1]
                scenario = next(item for item in scenarios if item[0] == current['case_id'])
                case_id, target, hint, ids = scenario
                if name == 'router':
                    return {'status': 'route', 'tasks': [{'agent': 'tour_guide', 'request': request}]}
                if name == 'tour_guide_targets':
                    return {'targets': [{'name': target, 'location_hint': hint}], 'language': 'vi'}
                if name == 'tour_guide_identity':
                    assert case_id != 'empty'
                    candidate_ids = [poi['_id'] for poi in data['candidates']]
                    self.assertCountEqual(candidate_ids, [f'{i:02}' for i in range(1, 12)])
                    if case_id == 'matched':
                        assert candidate_ids[0] == '11'
                        assert data['location_hint'] == '11 Đường Mẫu'
                    return {'poi_ids': ids, 'reason': 'Kết quả đối chiếu.'}
                if name == 'tour_guide_narration':
                    assert case_id == 'matched'
                    assert data['poi']['description'] == 'Tư liệu chi nhánh 11.'
                    return {'text': 'Tư liệu chi nhánh 11.'}
                raise AssertionError(f'Unexpected caller {name}')

            callers[name] = AsyncMock(side_effect=call)
            return callers[name]

        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            args = SimpleNamespace(device='auto', provider='gemini', env_file=None,
                                   quiet=True, resume=False)
            with patch.object(execution, 'SdkCaller', side_effect=create_caller), \
                 patch.object(execution.asyncio, 'sleep', new=AsyncMock()), \
                 patch('builtins.print'):
                asyncio.run(execution.execute(args, branches, cases, out))
            results = {
                case_id: json.loads((out / case_id / 'result.json').read_text())
                for case_id, *_ in scenarios
            }

        self.assertEqual(callers['tour_guide_identity'].await_count, 4)
        callers['tour_guide_narration'].assert_awaited_once()
        callers['response_composer'].assert_not_awaited()
        for case_id, expected in [('matched', 'matched'), ('ambiguous', 'ambiguous'),
                                  ('rejected', 'not_found'), ('empty', 'not_found')]:
            saved = results[case_id]
            self.assertEqual(saved['status'], 'completed')
            payload = saved['result']['task_results'][0]['result']
            self.assertEqual(payload['places'][0]['status'], expected)
            self.assertEqual(saved['result']['answer'], payload['answer'])
            self.assertEqual(len(payload['pois']), int(expected == 'matched'))
        self.assertIn('Tư liệu chi nhánh 11.', results['matched']['result']['answer'])
        self.assertIn('11 Đường Mẫu', results['matched']['result']['answer'])
        ambiguous = results['ambiguous']['result']['answer']
        self.assertIn('Bạn muốn tìm hiểu địa điểm nào', ambiguous)
        places = results['ambiguous']['result']['task_results'][0]['result']['places']
        self.assertCountEqual([p['poi_id'] for p in places[0]['matches']], [f'{i:02}' for i in range(1, 12)])
        for i in range(1, 12):
            self.assertIn(f'{i} Đường Mẫu', ambiguous)
        self.assertNotIn('unlisted_matches', places[0])
        for case_id in ('rejected', 'empty'):
            self.assertIn('Cơ sở dữ liệu của tôi chưa có thông tin về', results[case_id]['result']['answer'])
        self.assertEqual(results['invalid_id']['status'], 'task_failed')
        self.assertEqual(results['invalid_id']['result']['task_results'][0]['error_type'], 'ValueError')
