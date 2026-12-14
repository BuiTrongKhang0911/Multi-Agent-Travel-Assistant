"""The optional narrative uses a verified plan and leaves a readable fallback."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from travel_agent.planning.pipeline import run_turn
from travel_agent.planning.tests.helpers import FakeLLM, make_spec, run, store
from travel_agent.planning.verify import requirement


class NarrationLLM(FakeLLM):
    def __init__(self, folder, answer):
        super().__init__(None, spec=make_spec(1, []))
        self.folder = folder
        self.answer = answer
        self.payload = None

    async def json(self, system, user, *, purpose='', temperature=0.1):
        if purpose != 'plan_narration':
            return await super().json(system, user, purpose=purpose, temperature=temperature)
        self.calls.append(purpose)
        self.payload = json.loads(user)
        assert (self.folder / 'output.json').is_file() and (self.folder / 'check.json').is_file()
        return self.answer


class NarrationTest(unittest.TestCase):
    def plan(self, folder, answer):
        db = store()
        place = db.find_by_name('Dinh Độc Lập')[0]
        llm = NarrationLLM(folder, answer)
        summary, _ = run(run_turn(
            'Lập lịch một ngày', folder, llm=llm, store=db, prefetch_routes=False, alternatives=0,
            required_sight_ids=[place.id], exact_sights=True,
            narration_query='Gợi ý Dinh Độc Lập rồi xếp lịch một ngày cho mình.',
        ))
        return summary, llm.payload, (folder / 'response.md').read_text(encoding='utf-8')

    def test_narration_uses_checked_output_and_original_question(self):
        with TemporaryDirectory() as tmp:
            summary, payload, response = self.plan(Path(tmp), {
                'intro': 'Mình xếp Dinh Độc Lập vào lịch một ngày.',
                'highlights': ['Dinh Độc Lập là điểm tham quan đã chọn.'],
            })
        self.assertEqual(summary['status'], 'complete')
        self.assertEqual(summary['narration_status'], 'generated')
        self.assertTrue(payload['question'].startswith('Gợi ý Dinh Độc Lập'))
        self.assertEqual(payload['status'], 'complete')
        self.assertTrue(all(row['status'] == 'pass' for row in payload['checks']))
        self.assertTrue(response.startswith('Mình xếp Dinh Độc Lập'))
        self.assertIn('**Vì sao chọn**', response)
        self.assertIn('**Chi phí ước tính cho cả đoàn:**', response)
        self.assertIn('**Kiểm tra yêu cầu**', response)

    def test_invalid_narration_preserves_the_plan(self):
        with TemporaryDirectory() as tmp:
            summary, _, response = self.plan(Path(tmp), {'intro': 'Dữ liệu lỗi', 'highlights': 'sai kiểu'})
        self.assertEqual(summary['status'], 'complete')
        self.assertEqual(summary['narration_status'], 'fallback')
        self.assertIn('**Dinh Độc Lập**', response)
        self.assertIn('**Kiểm tra yêu cầu**', response)
        self.assertNotIn('Dữ liệu lỗi', response)

    def test_missing_hotel_does_not_pass_amenity_check(self):
        row = requirement(store(), None, {'hotel': None}, {
            'id': 'r1', 'kind': 'hard', 'template': 'hotel_has', 'params': {'tags': ['bon_tam']},
        })
        self.assertEqual(row['status'], 'fail')
