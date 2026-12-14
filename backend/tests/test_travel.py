import json
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from app.services.travel import TravelJobs
from app.services.travel_runtime import present_task, run_job
from tests.poi_fixture import fixture_records


def wait_for(jobs, owner, identity):
    for _ in range(300):
        result = jobs.get(owner, identity)
        if result['status'] not in ('running', 'queued'):
            return result
        time.sleep(.01)
    raise AssertionError('Job did not finish')


class TravelTests(unittest.TestCase):
    def test_progress_and_private_followups(self):
        entered, release = threading.Event(), threading.Event()
        cases = []

        def runner(case, update):
            cases.append(case)
            task = {'id': 'task_1', 'agent': 'tour_guide', 'request': case['query'], 'status': 'completed',
                    'answer': 'Chọn chi nhánh', 'places': [], 'choices': [
                        {'id': 'example', 'name': 'Chi nhánh A', 'address': 'Đường A'}]}
            update(tasks=[task])
            entered.set()
            release.wait(3)
            return {'status': 'completed', 'tasks': [task], 'answer': 'Chọn chi nhánh'}

        jobs = TravelJobs(runner)
        self.addCleanup(jobs.close)
        self.addCleanup(release.set)
        initial = jobs.submit('user/1', 'Mình thích ăn chay, ngân sách 150.000 đồng.')
        self.assertTrue(entered.wait(2))
        partial = jobs.get('user/1', initial['id'])
        self.assertEqual(partial['status'], 'running')
        self.assertEqual(partial['tasks'][0]['choices'][0]['id'], 'example')
        self.assertNotIn('suggested_preference', initial)
        with self.assertRaises(KeyError):
            jobs.get('user/2', initial['id'])
        with self.assertRaises(KeyError):
            jobs.submit('user/2', 'Chọn nơi đó', parent_id=initial['id'], selected_place_id='example')
        with self.assertRaises(ValueError):
            jobs.submit('user/1', 'Chọn nơi đó', parent_id=initial['id'])
        release.set()
        wait_for(jobs, 'user/1', initial['id'])
        with self.assertRaises(ValueError):
            jobs.submit('user/1', 'Chọn nơi đó', parent_id=initial['id'], selected_place_id='other')
        reply = jobs.submit('user/1', 'Chi nhánh này', parent_id=initial['id'], selected_place_id='example')
        wait_for(jobs, 'user/1', reply['id'])
        self.assertEqual(cases[0]['router_context'], {})
        self.assertIn('150.000 đồng', cases[1]['router_context']['previous_turn'])
        self.assertEqual(cases[1]['context']['selected_place_name'], 'Chi nhánh A')
        self.assertIn('Đường A', cases[1]['router_context']['previous_turn'])

    def test_job_input_validation(self):
        jobs = TravelJobs()
        self.addCleanup(jobs.close)
        for value in (None, '', '  ', 123, 'x' * 8001):
            with self.subTest(query=value), self.assertRaises(ValueError):
                jobs.submit('guest/token', value)
        with self.assertRaises(ValueError):
            jobs.submit('guest/token', 'Gần đây?', location={'latitude': float('nan'), 'longitude': 100})

    def test_place_choices_and_verified_itinerary(self):
        matches = [{'_id': '4c089701009a0f477b6ce6bf'}, {'_id': '4ca6ea01b0b8236adc34a4e6'}]
        ambiguous = {'id': 'task_1', 'agent': 'tour_guide',
                     'result': {'places': [{'status': 'ambiguous', 'matches': matches}]}}
        lookup = {row['poi']['_id']: row['poi'] for row in fixture_records()}
        output = present_task(ambiguous, lookup=lookup)
        self.assertGreater(len(output['choices']), 1)
        self.assertTrue(all(choice['address'] and choice['_id'] for choice in output['choices']))
        fixture = Path(__file__).parent / 'fixtures/itinerary.json'
        plan = json.loads(fixture.read_text(encoding='utf-8'))
        folder = Path(self.enterContext(TemporaryDirectory()))
        (folder / 'check.json').write_text(json.dumps(plan.pop('check')), encoding='utf-8')
        grounding = plan.pop('revision_context')
        (folder / 'grounding.json').write_text(json.dumps(grounding), encoding='utf-8')
        task = {'id': 'task_2', 'agent': 'planning', 'result': {'plan': plan}}
        view = present_task(task, folder, lookup=lookup)
        self.assertEqual(view['plan']['check'], view['checks'])
        self.assertTrue(view['plan']['check']['all_hard_ok'])
        for day in view['plan']['days']:
            self.assertGreater(day['window_end'], day['leave'])
            for event in day['events']:
                self.assertIsInstance(event['latitude'], float)

    def test_real_runner_uses_router_context_with_offline_model(self):
        from travel_agent.orchestrator import execution
        captured = {}
        def caller(**options):
            async def answer(instructions, message):
                captured['instructions'] = instructions
                captured['input'] = json.loads(message)
                captured['api_key_variable'] = options.get('api_key_variable')
                return {'status': 'clarification_required', 'message': 'Bạn muốn tìm ở khu nào?', 'tasks': []}
            return answer
        updates = []
        case = {'case_id': 'offline', 'query': 'Gần đâu?', 'context': {}, 'router_context': {
            'confirmed_preferences': {'budget':'100.000 đồng'}, 'previous_turn':'Ăn trưa'}}
        self.enterContext(patch('app.services.travel_runtime.poi_repository',
                                return_value=SimpleNamespace(exists=lambda: None)))
        env_file = Path(self.enterContext(TemporaryDirectory())) / '.env'
        self.enterContext(patch('app.services.travel_runtime.env_path', return_value=env_file))
        keys = dict.fromkeys(execution.AGENT_GEMINI_KEYS.values(), 'local-test')
        self.enterContext(patch.dict('os.environ', keys, clear=True))
        with patch.object(execution, 'SdkCaller', side_effect=caller):
            output = run_job(case, lambda **data: updates.append(data))
        self.assertEqual(output['answer'], 'Bạn muốn tìm ở khu nào?')
        self.assertEqual(output['stage'], 'clarification_required')
        self.assertEqual(captured['api_key_variable'], 'GEMINI_API_KEY_ORCHESTRATOR')
        self.assertNotIn('confirmed_preferences', captured['input'])
        self.assertNotIn('confirmed_preferences', captured['instructions'])
        self.assertEqual(captured['input']['previous_turn'], 'Ăn trưa')
        self.assertIn('For a follow-up', captured['instructions'])
        self.assertTrue(updates)


if __name__ == '__main__':
    unittest.main()
