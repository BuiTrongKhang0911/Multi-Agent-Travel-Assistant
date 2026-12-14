"""Resume and pipeline ordering with fake callers, no API or model loads."""
import asyncio
from contextlib import redirect_stdout
from io import StringIO
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch,AsyncMock

from travel_agent.planning.kb.store import Store

from . import execution


def case(identity):
    return {'case_id':identity,'query':identity,'context':{},'requirements':[{'intent':'Cafe','criteria':[]}]}


def arguments(out,resume=False):
    return SimpleNamespace(device='cpu',provider='gemini',env_file=out/'unused.env',
        resume=resume,quiet=True,default_radius_m=3000)


class ExecutionResumeTests(unittest.TestCase):
    def execute(self,args,cases,out,events):
        async def pipeline(request,*a,**kw):
            events.append('pipeline:'+request.query)
            return {'routing':{'status':'route'},'task_results':[], 'answer':'Answer '+request.query}
        with patch.object(execution,'SdkCaller',return_value=object()), \
             patch.object(execution,'run',side_effect=pipeline), \
             patch.object(execution.asyncio,'sleep',new=AsyncMock()):
            asyncio.run(execution.execute(args,[],cases,out))

    def test_case_reporter_runs_after_saving_each_case_and_suppresses_stage_output(self):
        events = []

        async def pipeline(request, *_args, trace, **_kwargs):
            events.append(('run', request.query))
            routing = {'status': 'route'}
            trace('orchestrator.routing', routing)
            return {'routing': routing, 'task_results': [], 'answer': 'Answer ' + request.query}

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            args = arguments(out)

            async def report(item):
                folder = out / item['case_id']
                self.assertTrue((folder / 'result.json').is_file())
                self.assertTrue((folder / 'orchestrator_output.json').is_file())
                events.append(('score', item['case_id']))

            console = StringIO()
            with patch.object(execution, 'SdkCaller', return_value=object()), \
                 patch.object(execution, 'run', side_effect=pipeline), redirect_stdout(console):
                asyncio.run(execution.execute(args, [], [case('a'), case('b')], out, after_case=report))

        self.assertEqual(events, [('run', 'a'), ('score', 'a'), ('run', 'b'), ('score', 'b')])
        self.assertEqual(console.getvalue(), '')

    def test_mixed_intents_run_all_agents_before_one_composer_call(self):
        self.check_mixed_intents(gemini_agent_keys=False)

    def test_dedicated_gemini_key_routing_has_no_model_cooldown(self):
        self.check_mixed_intents(gemini_agent_keys=True)

    def check_mixed_intents(self, *, gemini_agent_keys):
        questions = {
            'recommendation': 'Gợi ý 2 bảo tàng ở Quận 1',
            'tour_guide': 'Kể lịch sử Bưu điện Trung tâm Sài Gòn',
            'planning': 'Lập lịch một ngày ở TP.HCM',
        }
        answers = {
            'recommendation': 'Hai bảo tàng được chọn.',
            'tour_guide': 'Thông tin lịch sử từ hồ sơ Bưu điện.',
            'planning': 'Bạn muốn đi ngày nào?',
        }
        events = []
        client_options = {}

        def caller(*, name='router', **kwargs):
            client_options[name] = kwargs

            async def respond(_prompt, payload):
                if name == 'router':
                    return {'status': 'route', 'tasks': [{'agent': agent, 'request': questions[agent]}
                            for agent in ('planning', 'recommendation', 'tour_guide')]}
                self.assertEqual(name, 'response_composer')
                events.append('composer')
                tasks = json.loads(payload)['tasks']
                self.assertEqual({task['agent']: task['answer'] for task in tasks}, answers)
                return {'intro': 'Đây là kết quả theo từng yêu cầu.', 'answer_task_ids': [task['task_id'] for task in tasks],
                        'transitions': [{'before_task_id': tasks[2]['task_id'], 'text': 'Về lịch trình.'}]}
            return respond

        async def recommend(request, *args, **kwargs):
            events.append('recommendation')
            self.assertEqual(request.request, questions['recommendation'])
            return {'answer': answers['recommendation'], 'pois': []}

        async def guide(request, *args, **kwargs):
            events.append('tour_guide')
            self.assertEqual(request, questions['tour_guide'])
            return {'answer': answers['tour_guide'], 'pois': []}

        async def plan(request, folder, *, llm, narration_query, store):
            events.append('planning')
            self.assertEqual(request, questions['planning'])
            self.assertEqual(narration_query, '. '.join(questions.values()))
            folder.mkdir(parents=True)
            (folder / 'response.md').write_text(answers['planning'], encoding='utf8')
            return {'status': 'asked_user', 'stage': 'decide'}, {}

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            args = arguments(out)
            args.gemini_agent_keys = gemini_agent_keys
            with patch.object(execution, 'SdkCaller', side_effect=caller), \
                 patch.object(execution, 'recommend_by_labels', side_effect=recommend), \
                 patch.object(execution, 'guide', side_effect=guide), \
                 patch('travel_agent.planning.llm.Gemini') as gemini, \
                 patch('travel_agent.planning.pipeline.run_turn', side_effect=plan), \
                 patch.object(execution.asyncio, 'sleep', new=AsyncMock()) as sleep, patch('builtins.print'):
                asyncio.run(execution.execute(
                    args, [], [{'case_id': 'mixed', 'query': '. '.join(questions.values())}], out,
                    planning_store=Store([]),
                ))
            if gemini_agent_keys:
                self.assertEqual({name: options['api_key_variable'] for name, options in client_options.items()}, {
                    'router': 'GEMINI_API_KEY_ORCHESTRATOR',
                    'dependency_condition': 'GEMINI_API_KEY_ORCHESTRATOR',
                    'dependency_selection': 'GEMINI_API_KEY_ORCHESTRATOR',
                    'place_name_resolver': 'GEMINI_API_KEY_RECOMMENDATION',
                    'recommendation_search_planner': 'GEMINI_API_KEY_RECOMMENDATION',
                    'recommendation_composer': 'GEMINI_API_KEY_RECOMMENDATION',
                    'recommendation_label': 'GEMINI_API_KEY_RECOMMENDATION',
                    'recommendation_label_check': 'GEMINI_API_KEY_RECOMMENDATION',
                    'tour_guide_targets': 'GEMINI_API_KEY_TOUR_GUIDE',
                    'tour_guide_identity': 'GEMINI_API_KEY_TOUR_GUIDE',
                    'tour_guide_narration': 'GEMINI_API_KEY_TOUR_GUIDE',
                    'response_composer': 'GEMINI_API_KEY_ORCHESTRATOR',
                })
                self.assertTrue(all(options['model'] == 'gemini-3.5-flash-lite' for options in client_options.values()))
                gemini.assert_called_once_with(env_file=args.env_file, model='gemini-3.5-flash-lite',
                                               api_key_variable='GEMINI_API_KEY_PLANNING', cooldown=0, retry_backoff=False)
                sleep.assert_not_awaited()
            else:
                gemini.assert_called_once_with(env_file=args.env_file)
            saved = json.loads((out / 'mixed' / 'result.json').read_text())

        self.assertEqual(events, ['recommendation', 'tour_guide', 'planning', 'composer'])
        self.assertEqual(saved['status'], 'completed')
        result = saved['result']
        self.assertEqual(result['intent_counts'], dict.fromkeys(questions, 1))
        self.assertEqual(result['task_results'][-1]['result']['planning_status'], 'asked_user')
        self.assertEqual(result['answer'], '\n\n'.join(['Đây là kết quả theo từng yêu cầu.',
                                                        answers['recommendation'], answers['tour_guide'],
                                                        'Về lịch trình.', answers['planning']]))

    def test_planning_uses_only_the_linked_source_and_asks_if_it_is_short(self):
        import travel_agent.planning.kb.store as planning_store
        from travel_agent.planning.pipeline import run_turn
        from travel_agent.planning.tests.helpers import FakeLLM, make_spec, store

        db = store()
        names = ['Bảo tàng Chứng tích Chiến tranh', 'Dinh Độc Lập', 'Bưu điện Trung tâm Sài Gòn']
        pois = [db.find_by_name(name)[0].raw for name in names]
        ids = [poi['_id'] for poi in pois]
        spec = make_spec(1, [], start_weekday='sunday', day_start='09:00')
        spec['linked_sight_lock'] = {'refs': ['ref_1', 'ref_2', 'ref_3'],
                                     'source_text': 'chỉ ghé đúng ba điểm vừa gợi ý'}
        recommendation_calls = []

        def caller(*, name='router', **kwargs):
            async def respond(_prompt, payload):
                if name == 'router':
                    return {'status': 'route', 'tasks': [
                        {'agent': 'planning', 'request': 'Xếp lịch Chủ nhật từ 9h, chỉ ghé đúng ba điểm vừa gợi ý',
                         'source_tasks': [3]},
                        {'agent': 'recommendation', 'request': 'Gợi ý khách sạn'},
                        {'agent': 'recommendation', 'request': 'Gợi ý ba điểm tham quan'},
                    ]}
                if name == 'dependency_selection':
                    references = json.loads(payload)['linked_references']
                    self.assertEqual([row['_id'] for row in references.values()], ids)
                    return {'poi_refs': list(references)}
                self.assertEqual(name, 'response_composer')
                return {'intro': '', 'transitions': [],
                        'answer_task_ids': [task['task_id'] for task in json.loads(payload)['tasks']]}
            return respond

        async def recommend(request, *args, **kwargs):
            recommendation_calls.append(request.request)
            if request.request == 'Gợi ý khách sạn':
                chosen, count = [db.by_role('lodging')[0].raw], 1
            else:
                chosen, count = (pois if len(recommendation_calls) == 2 else pois[:2]), 3
            return {'answer': request.request, 'pois': chosen, 'search_results': [
                {'status': 'complete' if len(chosen) == count else 'insufficient_results',
                 'requested_count': count, 'pois': chosen},
            ]}

        async def offline_run(message, folder, **kwargs):
            return await run_turn(message, folder, oracle_spec=spec, prefetch_routes=False,
                                  alternatives=0, seconds=5, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            args = arguments(out)
            cases = [{'case_id': key, 'query': 'Gợi ý khách sạn và ba điểm tham quan rồi lập lịch Chủ nhật.'}
                     for key in ('full', 'short')]
            with patch.object(execution, 'SdkCaller', side_effect=caller), \
                 patch.object(execution, 'recommend_by_labels', side_effect=recommend), \
                 patch.object(planning_store, 'get_store', return_value=db), \
                 patch('travel_agent.planning.llm.Gemini', return_value=FakeLLM(None)), \
                 patch('travel_agent.planning.pipeline.run_turn', side_effect=offline_run) as planner, \
                 patch.object(execution.asyncio, 'sleep', new=AsyncMock()), patch('builtins.print'):
                asyncio.run(execution.execute(args, [], cases, out))
            planner.assert_awaited_once()
            full_result = json.loads((out / 'full' / 'result.json').read_text())['result']
            full = full_result['task_results'][-1]
            short = json.loads((out / 'short' / 'result.json').read_text())['result']
            plan = json.loads((out / 'full' / 'tasks' / 'task_3' / 'output.json').read_text())['plan']

        self.assertEqual(full['depends_on'], ['task_2'])
        self.assertEqual(full['result']['required_sight_ids'], ids)
        self.assertCountEqual(full['result']['scheduled_sight_ids'], ids)
        self.assertTrue(full_result['answer'].endswith(full['result']['answer']))
        events = [event for day in plan['days'] for event in day['events'] if event['kind'] == 'sight']
        self.assertTrue(all(event['start'] >= 9 * 60 for event in events))
        self.assertEqual(short['task_results'][-1]['status'], 'skipped_dependency')
        self.assertEqual(short['task_results'][-1]['result']['dependency_status'], 'needs_clarification')
        self.assertIn('Danh sách gợi ý chưa đủ', short['answer'])

    def test_code_changed_resume_keeps_completed_and_retries_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp);first=case('a');second=case('b')
            for item,status in [(first,'completed'),(second,'failed')]:
                folder=out/item['case_id'];folder.mkdir()
                execution.save(folder/'case.json',item)
                execution.save(folder/'result.json',{'status':status,'summary':{'case_id':item['case_id'],'status':status}})
            before=(out/'a/result.json').read_bytes()
            execution.save(out/'b/tasks/task_1/agent1_raw_output.json',{'old':'raw response'})
            events=[];self.execute(arguments(out,True),[first,second],out,events)
            self.assertEqual(events,['pipeline:b'])
            self.assertEqual((out/'a/result.json').read_bytes(),before)
            self.assertFalse((out/'b/run_manifest.json').exists())
            self.assertTrue(list((out/'b/attempts').glob('*/result.json')))
            self.assertTrue(list((out/'b/attempts').glob('*/tasks/task_1/agent1_raw_output.json')))

    def test_resume_is_status_only_even_if_inputs_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp);saved=case('a')
            execution.save(out/'case.json',saved);execution.save(out/'result.json',{'status':'completed'})
            changed={**saved,'metadata':{'revision':2},'context':{'origin':None,'city':None}}
            self.assertTrue(execution.reusable_case(out,changed))
            self.assertTrue(execution.reusable_case(out,{**changed,'query':'Different request'}))
            (out/'case.json').unlink()
            self.assertTrue(execution.reusable_case(out,changed))
            execution.save(out/'result.json',{'status':'failed'})
            self.assertFalse(execution.reusable_case(out,changed))



    def test_summary_upsert_preserves_other_batches_and_replaces_failed_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            execution.update_summary(out, {'case_id': 'a'})
            execution.update_summary(out, {'case_id': 'b', 'pipeline_status': 'failed'})
            execution.update_summary(out, {'case_id': 'b', 'pipeline_status': 'completed'})
            data = json.loads((out/'summary.json').read_text())
            self.assertEqual(data['case_count'], 2)


if __name__=='__main__':unittest.main()
