"""Offline checks for specialist evaluation and cache isolation."""
import unittest

if __package__:
    from . import run
else:
    import run
from metrics import single


class BranchTests(unittest.TestCase):
    def test_minimal_guide_evidence(self):
        from types import SimpleNamespace
        store = SimpleNamespace(pois={'a': SimpleNamespace(raw=dict(
            canonical_name='A', address='Street', latitude=1, phone='123',
            visit_duration=dict(min_minutes=20, max_minutes=60, source_urls=['private'])))})
        place = dict(status='ambiguous', matches=[dict(poi_id='a')])
        result = dict(task_results=[dict(agent='tour_guide', status='completed',
                                         result=dict(places=[place], answer='A'))])
        evidence = run.evidence_for(result, store, 'tour_guide')
        self.assertEqual(set(evidence['a']), {'canonical_name', 'address'})
        place['status'] = 'matched'
        evidence = run.evidence_for(result, store, 'tour_guide')
        self.assertEqual(evidence['a']['visit_duration'], dict(min_minutes=20, max_minutes=60))
        self.assertEqual(evidence['a']['phone'], '123')
        self.assertIn('costs', evidence['a'])
        self.assertNotIn('latitude', evidence['a'])
        result['task_results'][0]['result']['answer'] = 'Different wording'
        self.assertEqual(evidence, run.evidence_for(result, store, 'tour_guide'))

    def test_empty_review_of_listed_place_needs_repair(self):
        payload = dict(final_answer='Hotel A, Street', review_id='v7',
                       evidence={'a': dict(canonical_name='Hotel A')})
        review = dict(answer_correct=True, claims=[], reason='ok', review_id='v7')
        with self.assertRaisesRegex(ValueError, 'Extract factual'):
            run.final_answer.score(payload, review, code_pass=True)

    def test_distinct_rooms_with_same_price_require_separate_quotes(self):
        from metrics.evidence import facts, FIELDS
        options = [dict(amount=500000, description=name) for name in ('Twin', 'King')]
        poi = facts({}, FIELDS['recommended'], dict(eligible_rooms=options))
        self.assertEqual(poi['eligible_rooms'], options)
        lines = ['- **Giá tham khảo:** 500,000 VND ' + name for name in ('Twin', 'King')]
        payload = dict(agent='recommendation', final_answer=chr(10).join(lines),
                       review_id='test', evidence={'hotel': poi})
        claims = [dict(quote=line, supported=True, evidence_id='hotel') for line in lines]
        review = dict(answer_correct=True, claims=claims[:1], reason='ok', review_id='test')
        with self.assertRaisesRegex(ValueError, 'per displayed price'):
            run.final_answer.score(payload, review, code_pass=True)
        review['claims'] = claims
        self.assertEqual(run.final_answer.score(payload, review, code_pass=True)['claims'], 2)

    def test_planning_has_no_judge(self):
        self.assertNotIn('planning', run.JUDGE_KEYS)
        for flag in ('conflict_detected', 'final_pass'):
            self.assertEqual(single.review({'agent': 'planning'}, {}, {}, {}, {flag: True}),
                             (None, {'code_pass': True}))

    def test_review_uses_only_its_card(self):
        tasks = [dict(agent=a, status='completed', result=dict(answer=a))
                 for a in ('recommendation', 'tour_guide')]
        result = dict(task_results=tasks, answer='legacy text')
        report = dict(passed=True, candidates=[], fields={}, statuses=[], exact_match=True)
        payloads = []
        for task in tasks:
            agent = task['agent']
            payload, _ = single.review(dict(agent=agent, query='question'), {'gold': {}},
                                       result, {}, report)
            self.assertEqual(payload['final_answer'], agent)
            payloads.append(payload)
        self.assertNotEqual(payloads[0]['rubric'], payloads[1]['rubric'])
        self.assertNotEqual(payloads[0]['review_id'], payloads[1]['review_id'])

    def test_failed_code_gates_correctness(self):
        payload = dict(final_answer='answer', review_id='new')
        review = dict(answer_correct=True, claims=[], reason='ok', review_id='old')
        with self.assertRaises(ValueError):
            run.final_answer.score(payload, review, code_pass=True)
        review['review_id'] = 'new'
        score = run.final_answer.score(payload, review, code_pass=False)
        self.assertEqual(score['answer_correctness'], 0)
        self.assertEqual(score['groundedness'], 0)


if __name__ == '__main__':
    unittest.main()
