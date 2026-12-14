"""Regression tests for routing and consuming linked POI references."""

import asyncio
from itertools import permutations
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

from pydantic import ValidationError

from .dependencies import DependencyError, collect_references, guide_references
from .dependency_selection import select_dependency
from .orchestrator import ModelRoutingOutput, ModelTask, RoutingInput, Task, route
from .pipeline import execute_tasks
from ..place_lookup.tour_guide import guide
from ..planning.pipeline import run_turn
from ..planning.spec.parser import parse
from ..planning.tests.helpers import FakeLLM, make_spec, store
from ..recommendation.label_search import LabelCatalogue, _search_location, linked_schedule_facts, recommend_by_labels
from ..recommendation.planner.family_selector import FamilyRequest
from ..recommendation.planner.label_planner import Search, plan_label_search


class DependencyTests(unittest.IsolatedAsyncioTestCase):
    async def test_ready_handlers_overlap_and_planning_is_exclusive(self):
        roles = ['recommendation', 'tour_guide', 'planning', 'planning']
        tasks = [Task(id=f'task_{index}', agent=role, request=f'Goal {index}')
                 for index, role in enumerate(roles, 1)]
        running = set()
        three_ready = asyncio.Event()
        observed_parallel_agents = []
        started = []

        async def handler(task, _previous):
            if task.agent == 'planning':
                self.assertNotIn('planning', running)
            running.add(task.agent)
            started.append(task.id)
            if len(running) == 3 and not three_ready.is_set():
                observed_parallel_agents.append(set(running))
                three_ready.set()
            await asyncio.wait_for(three_ready.wait(), timeout=2)
            running.remove(task.agent)
            return {'answer': task.id}

        result = await execute_tasks(tasks, {role: handler for role in roles})
        self.assertEqual(observed_parallel_agents, [set(roles)])
        self.assertLess(started.index('task_3'), started.index('task_4'))
        self.assertEqual([task['id'] for task in result], [task.id for task in tasks])
        self.assertTrue(all(task['status'] == 'completed' for task in result))

    async def test_fanout_prepares_without_waiting_for_other_sources(self):
        tasks = [Task(id=f'task_{index}', agent=role, request=f'Goal {index}', depends_on=sources)
                 for index, (role, sources) in enumerate([
                     ('recommendation', []), ('tour_guide', []),
                     ('tour_guide', ['task_1']), ('planning', ['task_1', 'task_2']),
                 ], 1)]
        first_handoff = asyncio.Event()
        prepared = {}

        async def handler(task, _previous, handoff=None):
            if task.id == 'task_2':
                await asyncio.wait_for(first_handoff.wait(), timeout=2)
            return {'answer': task.id, 'handoff': handoff}

        async def prepare(task, previous):
            prepared[task.id] = [source['id'] for source in previous]
            if task.id == 'task_3':
                first_handoff.set()
            return prepared[task.id]

        result = await execute_tasks(tasks, {task.agent: handler for task in tasks}, prepare_dependency=prepare)
        self.assertEqual(prepared, {'task_3': ['task_1'], 'task_4': ['task_1', 'task_2']})
        self.assertTrue(all(task['status'] == 'completed' for task in result))

    def test_router_schema_exposes_only_source_tasks_for_dependencies(self):
        self.assertEqual(set(ModelTask.model_json_schema()['properties']), {'agent', 'request', 'source_tasks'})

    async def test_dependency_selector_uses_the_original_question_to_scope_an_ordinal(self):
        task = Task(id='task_2', agent='tour_guide', request='Thuyết minh điểm đầu tiên trong danh sách gợi ý',
                    depends_on=['task_1'])
        query = 'Gợi ý ba địa điểm rồi thuyết minh điểm đầu tiên trong số các bảo tàng ở danh sách đó.'
        source = {'id': 'task_1', 'agent': 'recommendation', 'status': 'completed', 'result': {
            'search_results': [{'target': 'sight', 'requested_count': 3, 'pois': [
                {'fsq_place_id': 'temple', 'canonical_name': 'Chùa', 'category': 'buddhist_temple'},
                {'fsq_place_id': 'museum_a', 'canonical_name': 'Bảo tàng A', 'category': 'history_museum'},
                {'fsq_place_id': 'museum_b', 'canonical_name': 'Bảo tàng B', 'category': 'art_museum'},
            ]}],
        }}
        references = collect_references(task, [source])
        caller = AsyncMock(return_value={'poi_refs': ['ref_2']})

        handoff = await select_dependency(task, references, caller, original_query=query)

        caller.assert_awaited_once()
        payload = json.loads(caller.await_args.args[1])
        self.assertEqual(payload['original_query'], query)
        self.assertEqual(payload['request'], task.request)
        self.assertEqual(set(payload['linked_references']), {'ref_1', 'ref_2', 'ref_3'})
        self.assertEqual([row['poi']['fsq_place_id'] for row in handoff.references.values()], ['museum_a'])

    async def test_handoff_deduplicates_a_place_and_keeps_schedule_out_of_poi_records(self):
        task = Task(id='task_3', agent='tour_guide', request='Thuyết minh bảo tàng ngày 2 trong các gợi ý.',
                    depends_on=['task_1', 'task_2'])
        poi = {'fsq_place_id': 'museum', 'canonical_name': 'Bảo tàng A', 'description': 'Giới thiệu bảo tàng.'}
        references = {
            'ref_1': {'poi': poi, 'source_task_id': 'task_1', 'source_agent': 'recommendation'},
            'ref_2': {'poi': poi, 'source_task_id': 'task_2', 'source_agent': 'planning',
                      'kind': 'sight', 'day': 2, 'start': 600, 'end': 660},
        }
        caller = AsyncMock(return_value={'poi_refs': ['ref_2', 'ref_1']})

        handoff = await select_dependency(task, references, caller)

        self.assertEqual(json.loads(caller.await_args.args[1])['linked_references']['ref_2']['day'], 2)
        self.assertEqual(handoff.references, {'ref_1': {'poi': poi}})
        self.assertEqual(handoff.origins['ref_1']['source_task_id'], 'task_2')

    async def test_ranked_handoff_sends_both_sources_to_the_model(self):
        task = Task(id='task_3', agent='tour_guide', depends_on=['task_1', 'task_2'],
                    request='Trong các điểm được xếp vào ngày 2, giới thiệu điểm xếp hạng cao nhất trong danh sách gợi ý.')
        pois = {name: {'fsq_place_id': name, 'canonical_name': name} for name in ('A', 'B', 'C')}
        references = {
            f'ref_{index}': {'poi': pois[name], 'source_task_id': 'task_1', 'source_agent': 'recommendation',
                             'position': index, 'group': 1}
            for index, name in enumerate(pois, 1)
        }
        references.update({
            'ref_4': {'poi': pois['A'], 'source_task_id': 'task_2', 'source_agent': 'planning', 'day': 1},
            'ref_5': {'poi': pois['C'], 'source_task_id': 'task_2', 'source_agent': 'planning', 'day': 2, 'start': 540},
            'ref_6': {'poi': pois['B'], 'source_task_id': 'task_2', 'source_agent': 'planning', 'day': 2, 'start': 600},
        })
        caller = AsyncMock(return_value={'poi_refs': ['ref_2']})

        handoff = await select_dependency(task, references, caller)

        self.assertEqual(handoff.references, {'ref_1': {'poi': pois['B']}})
        caller.assert_awaited_once()
        candidates = json.loads(caller.await_args.args[1])['linked_references']
        self.assertEqual(candidates['ref_2']['recommendation_rank'], 2)
        self.assertEqual(candidates['ref_6']['day'], 2)
        self.assertNotIn('recommendation_rank', candidates['ref_6'])
        self.assertNotIn('position', candidates['ref_6'])
        self.assertEqual(candidates['ref_2']['_id'], candidates['ref_6']['_id'])

    async def test_handoff_sends_the_sight_and_meal_times_to_the_model(self):
        task = Task(id='task_2', agent='recommendation', depends_on=['task_1'],
                    request='Tìm quán gần điểm tham quan ngay trước bữa trưa ngày 2, mở suốt giờ ăn trưa đó.')
        events = [('older', 2, 'sight', 480, 530), ('previous_day', 1, 'sight', 675, 710),
                  ('late_visit', 2, 'sight', 650, 730), ('anchor', 2, 'sight', 560, 650),
                  ('meal', 2, 'lunch', 690, 750)]
        references = {
            f'ref_{index}': {'poi': {'fsq_place_id': name, 'canonical_name': name},
                             'source_task_id': 'task_1', 'source_agent': 'planning',
                             'day': day, 'kind': kind, 'start': start, 'end': end}
            for index, (name, day, kind, start, end) in enumerate(events, 1)
        }
        caller = AsyncMock(return_value={'poi_refs': ['ref_4']})

        handoff = await select_dependency(task, references, caller)

        self.assertEqual(handoff.references['ref_1']['poi']['fsq_place_id'], 'anchor')
        caller.assert_awaited_once()
        candidates = json.loads(caller.await_args.args[1])['linked_references']
        self.assertEqual(candidates['ref_4']['end'], 650)
        self.assertEqual(candidates['ref_5']['start'], 690)

    async def test_each_directed_pair_executes_the_source_first(self):
        roles = ('planning', 'recommendation', 'tour_guide')
        for source, consumer in permutations(roles, 2):
            with self.subTest(source=source, consumer=consumer):
                model = AsyncMock(return_value={'tasks': [
                    {'agent': consumer, 'request': 'Use that result.', 'source_tasks': [2]},
                    {'agent': source, 'request': 'Find the source fact.'},
                ]})
                routed = await route(RoutingInput(query='Use the result of the other task.'), model)

                async def source_handler(task, previous):
                    self.assertEqual(previous, [])
                    return {'answer': 'Source.'}

                async def consumer_handler(task, previous):
                    self.assertEqual(task.depends_on, [previous[0]['id']])
                    self.assertEqual(previous[0]['agent'], source)
                    return {'answer': 'Consumed.'}

                executed = await execute_tasks(routed.tasks, {source: source_handler, consumer: consumer_handler})
                self.assertEqual([item['agent'] for item in executed], [source, consumer])
                self.assertTrue(all(item['status'] == 'completed' for item in executed))

    def test_cycle_is_rejected(self):
        with self.assertRaisesRegex(ValidationError, 'circular dependencies'):
            ModelRoutingOutput.model_validate({'tasks': [
                {'agent': 'planning', 'request': 'Plan it.', 'source_tasks': [2]},
                {'agent': 'tour_guide', 'request': 'Explain it.', 'source_tasks': [1]},
            ]})

    async def test_a_condition_can_use_the_only_source_when_the_router_omits_the_link(self):
        model = AsyncMock(return_value={'tasks': [
            {'agent': 'tour_guide', 'request': 'Giải thích hai khu.'},
            {'agent': 'recommendation', 'request': 'Tìm quán gần cổng khu nước.',
             'condition': 'Khu nước phù hợp hơn với trẻ nhỏ.'},
        ]})
        routing = await route(RoutingInput(query='So sánh hai khu rồi tìm quán nếu khu nước phù hợp hơn.'), model)
        self.assertEqual(routing.tasks[1].depends_on, [routing.tasks[0].id])

    async def test_recommendation_keeps_an_explicit_count_spelled_in_vietnamese(self):
        planner = AsyncMock(return_value={'searches': [{'target': 'sight', 'filter': {}}]})
        plan = await plan_label_search(FamilyRequest(request='Gợi ý một điểm tham quan nổi tiếng.'),
                                      {'sight': {}}, planner)
        self.assertEqual(plan.searches[0].requested_count, 1)
        self.assertTrue(plan.searches[0].count_explicit)

    def test_actual_plan_can_supply_events_even_when_relaxed(self):
        task = Task(id='task_2', agent='recommendation', request='Tìm quán gần đó', depends_on=['task_1'])
        source = {'id': 'task_1', 'agent': 'planning', 'status': 'completed', 'result': {
            'planning_status': 'relaxed', 'dependency_events': [
                {'day': 2, 'kind': 'sight', 'start': 600, 'poi': {'canonical_name': 'Điểm tham quan'}},
            ],
        }}
        with self.assertRaises(DependencyError):
            collect_references(task, [source])
        source['result']['plan'] = {'days': [{'day': 2}]}
        self.assertEqual(collect_references(task, [source])['ref_1']['source_planning_status'], 'relaxed')

    async def test_unusable_source_skips_its_consumer_and_keeps_independent_tasks(self):
        for agent, output, reason in (
            ('tour_guide', {'places': [{'status': 'ambiguous'}]}, 'ambiguous'),
            ('tour_guide', {'places': [{'status': 'not_found'}]}, 'not_found'),
            ('recommendation', {'search_results': [{'requested_count': 2, 'pois': [{'fsq_place_id': 'p'}]}]},
             'insufficient_results'),
            ('recommendation', {'search_results': [{'requested_count': 5, 'count_explicit': False, 'pois': []}]},
             'insufficient_results'),
            ('recommendation', {'search_results': [{'requested_count': 2, 'count_explicit': True,
                                                    'pois': [{'fsq_place_id': 'p'}, {'fsq_place_id': 'p'}]}]},
             'insufficient_results'),
            ('planning', {'plan': None}, 'plan_unavailable'),
        ):
            with self.subTest(reason=reason):
                consumer = 'recommendation' if agent == 'planning' else 'planning'
                independent = ({'recommendation', 'tour_guide', 'planning'} - {agent, consumer}).pop()
                source_task = Task(id='task_1', agent=agent, request='Source')
                dependent_task = Task(id='task_2', agent=consumer, request='Dependent', depends_on=['task_1'])
                independent_task = Task(id='task_3', agent=independent, request='Independent')
                downstream = AsyncMock()

                async def dependent(task, previous):
                    await downstream(collect_references(task, previous))

                tasks = await execute_tasks([source_task, dependent_task, independent_task], {
                    agent: AsyncMock(return_value=output), consumer: dependent,
                    independent: AsyncMock(return_value={'answer': 'Independent'}),
                })
                downstream.assert_not_awaited()
                self.assertEqual([task['status'] for task in tasks],
                                 ['completed', 'skipped_dependency', 'completed'])
                self.assertEqual(tasks[1]['result']['dependency_reason'], reason)

    def test_recommendation_can_handoff_a_nonempty_list_below_the_default_count(self):
        from .execution import linked_pois

        task = Task(id='task_2', agent='planning', request='Ghép điểm đầu tiên vào lịch.', depends_on=['task_1'])
        poi = {'fsq_place_id': 'park', 'canonical_name': 'Công viên'}
        source = {'id': 'task_1', 'agent': 'recommendation', 'status': 'completed', 'result': {
            'search_results': [{'status': 'insufficient_results', 'requested_count': 5,
                                'count_explicit': False, 'pois': [poi]}],
        }}

        self.assertEqual(collect_references(task, [source])['ref_1']['poi'], poi)
        self.assertEqual(linked_pois(task, [source]), ([poi], True))

    async def test_recommendation_binds_anchor_and_meal_window_and_keeps_price(self):
        def meal(name, lat, closes, price):
            return {'poi': {'fsq_place_id': name, 'canonical_name': name, 'planning_role': 'food',
                            'category': 'restaurant', 'latitude': lat, 'longitude': 106.7,
                            'opening_hours': {'weekly_periods': [{'day_of_week': 'saturday', 'opens_at': '10:00',
                                                                   'closes_at': closes}]},
                            'costs': [{'type': 'food_item', 'currency_code': 'VND', 'amount': price}]}}

        rows = [meal('Đúng điều kiện', 10.701, '14:00', 80_000),
                meal('Đóng sớm', 10.702, '12:00', 80_000),
                meal('Quá giá', 10.702, '14:00', 150_000),
                meal('Quá xa', 10.725, '14:00', 80_000)]
        references = {
            'ref_1': {'poi': {'fsq_place_id': 'anchor', 'canonical_name': 'Điểm tham quan',
                              'latitude': 10.7, 'longitude': 106.7}, 'kind': 'sight', 'day': 2, 'end': 665,
                      'source_agent': 'planning', 'source_task_id': 'task_1'},
            'ref_2': {'poi': {'fsq_place_id': 'old', 'canonical_name': 'Quán trong lịch',
                              'latitude': 10.8, 'longitude': 106.7,
                              'dining': {'dish_tags': [{'tag': 'gà rán'}]},
                              'opening_hours': {'status': 'known'}}, 'kind': 'lunch',
                      'day': 2, 'weekday': 'saturday', 'start': 690, 'end': 750,
                      'source_agent': 'planning', 'source_task_id': 'task_1'},
        }

        async def planner(_prompt, payload):
            lunch = json.loads(payload)['linked_references']['ref_2']
            self.assertEqual(lunch['start'], 690)
            self.assertEqual(lunch['poi'], {'canonical_name': 'Quán trong lịch'})
            return {'searches': [{'target': 'meal', 'requested_count': 1, 'count_explicit': True,
                                  'filter': {}, 'location': {'mode': 'near_place', 'anchor_ref': 'ref_2', 'radius_m': 1000},
                                  'time_ref': 'ref_2', 'exclude_refs': ['ref_2'],
                                  'cost': {'max_amount': 100_000, 'currency_code': 'VND'}}]}

        with TemporaryDirectory() as tmp:
            recommendation = await recommend_by_labels(
                FamilyRequest(request='Một quán gần điểm trước bữa đó, mở suốt bữa trưa, giá tối đa 100.000đ'),
                LabelCatalogue(rows), planner, None, references=references,
            )
        self.assertEqual([poi['canonical_name'] for poi in recommendation['pois']], ['Đúng điều kiện'])
        self.assertEqual(recommendation['search_results'][0]['geography']['anchor_poi_id'], 'anchor')

        async def specialist_planner(_prompt, payload):
            data = json.loads(payload)
            self.assertEqual(data['selected_poi_refs'], ['ref_1'])
            self.assertNotIn('end', data['linked_references']['ref_1'])
            self.assertEqual(data['linked_references']['event_1']['start'], 690)
            return {'searches': [{'target': 'meal', 'requested_count': 1, 'count_explicit': True,
                                  'filter': {}, 'location': {'mode': 'near_place', 'anchor_ref': 'ref_1', 'radius_m': 1000},
                                  'time_ref': 'event_1', 'exclude_refs': ['event_1'],
                                  'cost': {'max_amount': 100_000, 'currency_code': 'VND'}}]}

        request = 'Một quán gần điểm trước bữa đó, mở suốt khung giờ ăn trưa đó ngày 2, giá tối đa 100.000đ'
        selected = {'ref_1': {'poi': references['ref_1']['poi']}}
        lunch = references['ref_2']
        events = [{**lunch, 'day': 1}, {**lunch, 'kind': 'dinner'}, lunch]
        facts = linked_schedule_facts(request, selected, events)
        self.assertEqual(list(facts), ['event_1'])
        self.assertEqual(facts['event_1']['poi'], {'_id': 'old', 'canonical_name': 'Quán trong lịch'})
        self.assertEqual(linked_schedule_facts('Tìm quán gần điểm vừa ghé.', selected, iter(events)), {})
        with TemporaryDirectory() as tmp:
            recommendation = await recommend_by_labels(
                FamilyRequest(request=request),
                LabelCatalogue(rows), specialist_planner, None,
                references=selected, schedule_facts=facts,
            )
        self.assertEqual([poi['canonical_name'] for poi in recommendation['pois']], ['Đúng điều kiện'])
        self.assertEqual(recommendation['search_results'][0]['geography']['anchor_poi_id'], 'anchor')

    async def test_tour_guide_uses_the_selected_scheduled_event(self):
        poi = {'fsq_place_id': 'p', 'canonical_name': 'Điểm cuối', 'description': 'Thông tin điểm cuối.'}
        refs = {'ref_1': {'poi': poi, 'kind': 'sight', 'day': 1, 'start': 850, 'end': 920}}
        target = AsyncMock(return_value={'targets': [], 'language': 'vi', 'source_refs': ['ref_1']})
        identity = AsyncMock()
        narrator = AsyncMock(return_value={'text': 'Đây là điểm cuối của lịch.'})
        result = await guide('Thuyết minh điểm cuối của lịch', [], target, identity, narrator, references=refs)
        self.assertEqual(result['pois'], [poi])
        self.assertEqual(json.loads(narrator.await_args.args[1])['linked_context']['start'], 850)
        identity.assert_not_awaited()

    async def test_recommendation_does_not_substitute_a_venue_for_its_gate(self):
        references = {'ref_1': {'poi': {'fsq_place_id': 'park', 'canonical_name': 'Công viên',
                                       'latitude': 10.7, 'longitude': 106.7}, 'source_agent': 'tour_guide'}}
        planner = AsyncMock(return_value={'searches': [{'target': 'meal', 'filter': {}, 'location': {'mode': 'near_place', 'anchor_ref': 'ref_1'}}]})
        with TemporaryDirectory() as tmp, self.assertRaisesRegex(DependencyError, 'đúng cổng'):
            await recommend_by_labels(FamilyRequest(request='Gợi ý quán gần cổng khu nước'),
                                      LabelCatalogue([]), planner, None, references=references)

    async def test_recommendation_resolves_scheduled_ordinal_by_day_and_visit_order(self):
        references = {
            f'ref_{index}': {
                'source_task_id': 'task_1', 'source_agent': 'planning', 'kind': kind, 'day': day,
                'start': start, 'poi': {'fsq_place_id': str(index), 'canonical_name': str(index),
                                        'latitude': 10.7, 'longitude': 106.7},
            } for index, (kind, day, start) in enumerate(
                [('sight', 2, 830), ('sight', 1, 610), ('lunch', 2, 750), ('sight', 2, 630)], 1)
        }
        search = Search.model_validate({'target': 'meal', 'filter': {}, 'location': {'mode': 'near_place', 'anchor_ref': 'ref_2'}})
        request = 'Tìm quán gần điểm tham quan thứ hai của ngày 2'
        _, geography = await _search_location(request, search, None, [], {}, 1000, None, None, references,
                                               resolve_scheduled_ordinal=True)
        self.assertEqual(geography['anchor_ref'], 'ref_1')

    async def test_recommendation_stops_on_unproven_linked_prerequisite(self):
        refs = {'ref_1': {'poi': {'fsq_place_id': 'p', 'canonical_name': 'Điểm tham quan'},
                          'source_agent': 'tour_guide'}}
        planner = AsyncMock(return_value={'searches': [], 'dependency_condition': {
            'status': 'unknown', 'explanation': 'Chưa rõ điều kiện đã đạt.'}})
        with TemporaryDirectory() as tmp, self.assertRaises(DependencyError) as raised:
            await recommend_by_labels(FamilyRequest(request='Nếu nơi đó thích hợp hơn, tìm quán gần đó.'),
                                      LabelCatalogue([]), planner, None, references=refs)
        self.assertEqual(raised.exception.reason, 'condition_unknown')

    def test_last_sight_selector_excludes_a_later_restaurant(self):
        refs = {f'ref_{i}': {'kind': kind, 'day': 1, 'start': time, 'source_agent': 'planning',
                             'source_task_id': 'task_1'}
                for i, (kind, time) in enumerate([('sight', 610), ('sight', 850), ('dinner', 1080)], 1)}
        result = guide_references('Thuyết minh điểm tham quan diễn ra cuối cùng trong lịch.', refs)
        self.assertEqual(list(result), ['ref_2'])

    async def test_planning_resolves_second_place_and_applies_its_time(self):
        db = store()
        points = [db.find_by_name(name)[0] for name in ('Dinh Độc Lập', 'Bảo tàng Chứng tích Chiến tranh')]
        references = {f'ref_{i}': {'poi': poi.raw, 'kind': 'sight', 'position': i}
                      for i, poi in enumerate(points, 1)}
        spec = make_spec(1, [{'id': 'r1', 'template': 'visit', 'source_text': 'ghé điểm thứ hai sau 14:00',
                             'params': {'target': 'sight', 'name': 'ref_2', 'start_after': '14:00'}}])
        spec['linked_sight_lock'] = {
            'refs': ['ref_1', 'ref_2'], 'source_text': 'chỉ ghé đúng hai điểm vừa gợi ý',
        }

        def respond(payload):
            self.assertEqual(payload['linked_references']['ref_2']['poi']['canonical_name'], points[1].name)
            if 'validation_errors' not in payload:
                return {**spec, 'linked_sight_lock': {**spec['linked_sight_lock'], 'refs': ['ref_2']}}
            self.assertIn('linked_sight_lock must cover all 2 requested sightseeing places',
                          payload['validation_errors'])
            return spec

        with TemporaryDirectory() as tmp, patch('travel_agent.planning.pipeline.write_narration',
                                                new=AsyncMock(return_value=None)):
            folder = Path(tmp)
            request = 'Xếp lịch một ngày chỉ ghé đúng hai điểm vừa gợi ý, ghé điểm thứ hai sau 14:00.'
            summary, _ = await run_turn(
                request, folder, llm=FakeLLM(None, spec=respond), store=db, references=references,
                prefetch_routes=False, alternatives=0, seconds=2,
            )
            result = json.loads((folder / 'output.json').read_text())
        self.assertEqual(summary['status'], 'complete')
        self.assertEqual(set(summary['scheduled_sight_ids']), {poi.id for poi in points})
        point = next(event for event in result['plan']['days'][0]['events'] if event['poi_id'] == points[1].id)
        self.assertGreaterEqual(point['start'], 840)

    async def test_planning_accepts_a_preselected_second_place_as_local_ref_one(self):
        db = store()
        point = db.find_by_name('Dinh Độc Lập')[0]
        clause = 'ghé điểm thứ hai sau 14:00'
        spec = make_spec(1, [{'id': 'r1', 'template': 'visit', 'source_text': clause,
                              'params': {'target': 'sight', 'name': 'ref_1', 'start_after': '14:00'}}])
        context = {'ref_1': {'poi': {'canonical_name': point.name, 'planning_role': point.role}}}
        message = f'Xếp lịch một ngày và {clause}.'
        actual, attempts = await parse(message, db, FakeLLM(None, spec=spec), linked_context=context,
                                       prepared_references=True)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(actual['requirements'][0]['params']['name'], 'ref_1')
        raw_context = {'ref_1': {**context['ref_1'], 'position': 1}}
        with self.assertRaisesRegex(ValueError, 'does not match the requested position 2'):
            await parse(message, db, FakeLLM(None, spec=spec), linked_context=raw_context)

    async def test_planning_uses_its_own_catalogue_for_tour_guide_sight_role(self):
        db = store()
        point = db.find_by_name('Dinh Độc Lập')[0]
        raw = {key: value for key, value in point.raw.items() if key != 'planning_role'}
        references = {'ref_1': {'poi': raw, 'source_agent': 'tour_guide', 'source_task_id': 'task_1'}}
        clause = 'chỉ ghé nơi vừa được thuyết minh'
        spec = make_spec(1, [])
        spec['linked_sight_lock'] = {'refs': ['ref_1'], 'source_text': clause}

        def respond(payload):
            self.assertEqual(payload['linked_references']['ref_1']['poi']['planning_role'], 'sightseeing')
            return spec

        with TemporaryDirectory() as tmp, patch('travel_agent.planning.pipeline.write_narration',
                                                new=AsyncMock(return_value=None)):
            result, _ = await run_turn(
                f'Lập lịch một ngày {clause}.', Path(tmp), llm=FakeLLM(None, spec=respond),
                store=db, references=references, prefetch_routes=False, alternatives=0, seconds=2,
            )
        self.assertEqual(result['status'], 'complete')
        self.assertEqual(result['scheduled_sight_ids'], [point.id])

    async def test_planning_can_choose_a_linked_lunch_with_its_own_price_and_time(self):
        db = store()
        names = ('Hoàng Ty - Võ Văn Tần', 'Morico — Lê Lợi', 'Nhà hàng Ngon - 160 Pasteur')
        cheap, costly, dinner = [db.find_by_name(name)[0] for name in names]
        linked_cheap = {**cheap.raw, '_id': 'linked-lunch-outside-planning-snapshot'}
        refs = {f'ref_{i}': {'poi': poi, 'kind': 'meal', 'position': i}
                for i, poi in enumerate((linked_cheap, costly.raw), 1)}
        lunch = {'meals': ['lunch']}
        spec = make_spec(1, [
            {'id': 'choice', 'template': 'count', 'params': {'target': 'meal', 'scope': lunch,
             'op': '==', 'k': 1, 'filter': {'names': ['ref_1', 'ref_2']}}},
            {'id': 'time', 'template': 'timing', 'params': {'target': 'meal', 'scope': lunch, 'filter': {},
             'start_after': '11:30', 'end_before': '12:30'}},
            {'id': 'price', 'template': 'price_cap', 'params': {'target': 'meal', 'scope': lunch,
             'amount': 100_000, 'unit': 'dish'}},
            {'id': 'dinner', 'template': 'visit', 'params': {'target': 'meal', 'name': dinner.name, 'meal': 'dinner'}},
        ])
        sight = db.find_by_name('Dinh Độc Lập')[0]
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            summary, _ = await run_turn('Chọn một trong hai quán cho bữa trưa.', folder,
                                        llm=None, oracle_spec=spec, store=db, references=refs,
                                        prefetch_routes=False, alternatives=0, seconds=4,
                                        required_sight_ids=[sight.id], exact_sights=True)
            result = json.loads((folder / 'output.json').read_text())
        self.assertEqual(summary['status'], 'complete')
        meals = {event['kind']: event for event in result['plan']['days'][0]['events'] if event['kind'] != 'sight'}
        self.assertEqual(meals['lunch']['poi_id'], linked_cheap['_id'])
        self.assertNotIn(linked_cheap['_id'], db.pois)
        self.assertEqual((meals['lunch']['start'], meals['lunch']['end']), (690, 750))
        self.assertEqual(meals['dinner']['poi_id'], dinner.id)
