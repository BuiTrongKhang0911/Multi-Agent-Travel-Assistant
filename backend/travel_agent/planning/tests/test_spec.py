import unittest

from travel_agent.planning.tests import helpers
from travel_agent.planning.tests.helpers import FakeLLM, run, store

from travel_agent.planning.spec import model, parser

T251 = 'Tụi mình có 2 người lớn, đi chơi Sài Gòn trong ngày. Trưa nhất định phải có bánh mì, nhưng bữa trưa phải tránh bánh mì.'


def _spec(requirements, **extra):
    spec = model.empty_spec()
    spec['core'].update(days=1, party={'adults': 2, 'children': [], 'seniors': 0, 'students': 0})
    spec['core_source_texts'] = ['Tụi mình có 2 người lớn', 'đi chơi Sài Gòn trong ngày']
    spec['requirements'] = requirements
    spec.update(extra)
    return spec


def _bread(rid, template, meals, text):
    params = {'target': 'meal', 'filter': {'dishes': ['bánh mì']}, 'scope': {'days': None, 'meals': meals}}
    if template == 'count':
        params.update(op='>=', k=1)
    return {'id': rid, 'kind': 'hard', 'priority': 3, 'template': template, 'params': params, 'source_text': text}


class ScopeHintTest(unittest.TestCase):
    def test_meal_named_in_text_needs_scope(self):
        spec = _spec([_bread('r1', 'count', None, 'Trưa nhất định phải có bánh mì'),
                      _bread('r2', 'avoid', ['lunch'], 'nhưng bữa trưa phải tránh bánh mì.')])
        errors = model.validate(spec, T251, store())
        hints = [e for e in errors if e.startswith(model.SCOPE_HINT)]
        self.assertEqual(len(hints), 1, errors)
        self.assertIn("['lunch']", hints[0])

    def test_scoped_spec_has_no_hint(self):
        spec = _spec([_bread('r1', 'count', ['lunch'], 'Trưa nhất định phải có bánh mì'),
                      _bread('r2', 'avoid', ['lunch'], 'nhưng bữa trưa phải tránh bánh mì.')])
        self.assertEqual(model.validate(spec, T251, store()), [])

    def test_toi_thieu_and_trip_length_are_not_meal_or_day(self):
        msg = 'Đi 3 ngày 2 đêm, mỗi bữa tối thiểu 50k'
        spec = _spec([{'id': 'r1', 'kind': 'hard', 'priority': 2, 'template': 'price_cap',
                       'params': {'target': 'meal', 'unit': 'person', 'amount': 50000},
                       'source_text': 'mỗi bữa tối thiểu 50k'}], core_source_texts=['Đi 3 ngày 2 đêm'])
        spec['core']['days'] = 3
        self.assertEqual([e for e in model.validate(spec, msg, store()) if e.startswith(model.SCOPE_HINT)], [])

    def test_day_named_in_text_needs_scope(self):
        msg = 'Đi 2 ngày, ngày 2 đừng xếp chùa'
        spec = _spec([{'id': 'r1', 'kind': 'hard', 'priority': 2, 'template': 'avoid',
                       'params': {'target': 'sight', 'filter': {'tags': ['chua']}},
                       'source_text': 'ngày 2 đừng xếp chùa'}], core_source_texts=['Đi 2 ngày'])
        spec['core']['days'] = 2
        hints = [e for e in model.validate(spec, msg, store()) if e.startswith(model.SCOPE_HINT)]
        self.assertEqual(len(hints), 1)
        self.assertIn('[2]', hints[0])


class IgnoredTest(unittest.TestCase):
    MSG = 'Đi 1 ngày. Mức ăn 100k hơi thấp. Ít nhất 3 điểm.'

    def _count3(self):
        return {'id': 'r1', 'kind': 'hard', 'priority': 2, 'template': 'count',
                'params': {'target': 'sight', 'filter': {}, 'op': '>=', 'k': 3}, 'source_text': 'Ít nhất 3 điểm'}

    def test_comment_with_a_number_can_be_ignored(self):
        spec = _spec([self._count3()], core_source_texts=['Đi 1 ngày'])
        self.assertTrue(any(e.startswith('dropped_requirement') for e in model.validate(spec, self.MSG, store())))
        spec['ignored'] = [{'source_text': 'Mức ăn 100k hơi thấp', 'reason': 'comment'}]
        self.assertEqual(model.validate(spec, self.MSG, store()), [])

    def test_instruction_to_the_assistant_can_be_ignored(self):
        msg = 'Đi 1 ngày. Ít nhất 3 điểm. Đừng bỏ yêu cầu nào nhé.'
        spec = _spec([self._count3()], core_source_texts=['Đi 1 ngày'])
        self.assertTrue(any('Đừng bỏ yêu cầu nào nhé' in e for e in model.validate(spec, msg, store())))
        spec['ignored'] = [{'source_text': 'Đừng bỏ yêu cầu nào nhé', 'reason': 'comment'}]
        self.assertTrue(any(e.startswith('ignored[0]') for e in model.validate(spec, msg, store())))
        spec['ignored'] = [{'source_text': 'Đừng bỏ yêu cầu nào nhé', 'reason': 'instruction'}]
        self.assertEqual(model.validate(spec, msg, store()), [])

    def test_core_time_needs_its_own_quote(self):
        # f03: "kết thúc lịch trước 2 giờ chiều" written as day_window AND as core.departure_time
        msg = 'Đi 1 ngày. Mình phải kết thúc lịch trước 2 giờ chiều.'
        window = {'id': 'r1', 'kind': 'hard', 'priority': 2, 'template': 'day_window',
                  'params': {'return_before': '14:00'}, 'source_text': 'Mình phải kết thúc lịch trước 2 giờ chiều'}
        spec = _spec([window], core_source_texts=['Đi 1 ngày'])
        spec['core']['departure_time'] = '14:00'
        self.assertTrue(any(e.startswith('core.departure_time') for e in model.validate(spec, msg, store())))
        spec['core_source_texts'] = ['Đi 1 ngày', 'Mình phải kết thúc lịch trước 2 giờ chiều']
        self.assertTrue(any('same clause' in e for e in model.validate(spec, msg, store())))
        spec['core']['departure_time'] = None
        self.assertEqual(model.validate(spec, msg, store()), [])

    def test_departure_time_with_its_own_quote_is_accepted(self):
        msg = 'Đi 1 ngày, chuyến bay về của mình lúc 18h.'
        spec = _spec([], core_source_texts=['Đi 1 ngày', 'chuyến bay về của mình lúc 18h'])
        spec['core']['departure_time'] = '18:00'
        self.assertEqual(model.validate(spec, msg, store()), [])

    def test_core_times_that_limit_the_trip_become_requirements(self):
        spec = _spec([], core_source_texts=['bay tới lúc 10h', 'chuyến bay về lúc 18h', 'bắt đầu từ 7h sáng'])
        spec['core'].update(days=2, arrival_time='10:00', departure_time='18:00', day_start='07:00', day_end='22:00')
        out = model.core_time_requirements(spec)
        by_id = {r['id']: r for r in out['requirements']}
        self.assertEqual(set(by_id), {'core.arrival_time', 'core.departure_time'})
        self.assertEqual(by_id['core.arrival_time']['params'], {'days': [1], 'leave_after': '10:00'})
        self.assertEqual(by_id['core.departure_time']['params'], {'days': [2], 'return_before': '18:00'})
        self.assertEqual(by_id['core.departure_time']['source_text'], 'chuyến bay về lúc 18h')
        # widening times (start earlier, end later than the default day) stay in core
        self.assertEqual((out['core']['day_start'], out['core']['day_end']), ('07:00', '22:00'))
        self.assertEqual(spec['core']['arrival_time'], '10:00')          # the parsed spec is not modified

    def test_reserved_core_ids(self):
        msg = 'Đi 1 ngày, ít nhất 3 điểm'
        spec = _spec([{'id': 'core.x', 'kind': 'hard', 'priority': 2, 'template': 'count',
                       'params': {'target': 'sight', 'filter': {}, 'op': '>=', 'k': 3}, 'source_text': 'ít nhất 3 điểm'}],
                     core_source_texts=['Đi 1 ngày'])
        self.assertTrue(any('reserved' in e for e in model.validate(spec, msg, store())))

    def test_day_window_needs_a_bound(self):
        msg = 'Đi 1 ngày, ra khỏi chỗ ở chậm nhất 10h'
        spec = _spec([{'id': 'r1', 'kind': 'hard', 'priority': 2, 'template': 'day_window',
                       'params': {'days': None}, 'source_text': 'ra khỏi chỗ ở chậm nhất 10h'}],
                     core_source_texts=['Đi 1 ngày'])
        self.assertTrue(any('day_window needs' in e for e in model.validate(spec, msg, store())))
        spec['requirements'][0]['params']['leave_before'] = '10:00'
        self.assertEqual(model.validate(spec, msg, store()), [])

    def test_a_requirement_cannot_be_ignored(self):
        spec = _spec([], core_source_texts=['Đi 1 ngày'],
                     ignored=[{'source_text': 'Mức ăn 100k hơi thấp', 'reason': 'comment'},
                              {'source_text': 'Ít nhất 3 điểm', 'reason': 'comment'}])
        errors = model.validate(spec, self.MSG, store())
        self.assertTrue(any(e.startswith('ignored[1]') for e in errors), errors)
        self.assertTrue(any('Ít nhất 3 điểm' in e and e.startswith('dropped_requirement') for e in errors), errors)


class ParserTest(unittest.TestCase):
    def test_scope_hints_alone_never_fail_the_turn(self):
        raw = {'core': {'days': 1, 'party': {'adults': 2}},
               'core_source_texts': ['Tụi mình có 2 người lớn', 'đi chơi Sài Gòn trong ngày'],
               'requirements': [_bread('r1', 'count', None, 'Trưa nhất định phải có bánh mì'),
                                _bread('r2', 'avoid', ['lunch'], 'nhưng bữa trưa phải tránh bánh mì.')]}
        spec, attempts = run(parser.parse(T251, store(), FakeLLM(None, spec=raw)))
        self.assertEqual(attempts[-1]['kind'], 'scope_hints_accepted')
        self.assertTrue(all(a['errors'] for a in attempts))

    def test_repair_round_fixes_the_scope(self):
        wrong = {'core': {'days': 1, 'party': {'adults': 2}},
                 'core_source_texts': ['Tụi mình có 2 người lớn', 'đi chơi Sài Gòn trong ngày'],
                 'requirements': [_bread('r1', 'count', None, 'Trưa nhất định phải có bánh mì'),
                                  _bread('r2', 'avoid', ['lunch'], 'nhưng bữa trưa phải tránh bánh mì.')]}
        right = {**wrong, 'requirements': [_bread('r1', 'count', ['lunch'], 'Trưa nhất định phải có bánh mì'),
                                           wrong['requirements'][1]]}
        spec, attempts = run(parser.parse(T251, store(), FakeLLM(
            None, spec=lambda payload: right if payload.get('validation_errors') else wrong)))
        self.assertEqual([a['kind'] for a in attempts], ['schema', 'ok'])
        self.assertEqual(spec['requirements'][0]['params']['scope']['meals'], ['lunch'])


if __name__ == '__main__':
    unittest.main()
