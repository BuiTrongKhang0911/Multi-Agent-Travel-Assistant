"""General repairs between the LLM answer and the solver: name resolution, built-in labels written as new tags,
empty filters, clock-only custom expressions, near-copied quotes and one-zone visits."""
import unittest

from travel_agent.planning.grounding import best_match, resolve_name
from travel_agent.planning.spec import model
from travel_agent.planning.tests.helpers import store


def _req(rid, template, params, text):
    return {'id': rid, 'kind': 'hard', 'priority': 2, 'template': template, 'params': params, 'source_text': text}


def _spec(requirements, quotes):
    spec = model.empty_spec()
    spec['core'].update(days=2, party={'adults': 2, 'children': [], 'seniors': 0, 'students': 0})
    spec['core_source_texts'] = quotes
    spec['requirements'] = requirements
    return spec


class NamedExclusiveSightTest(unittest.TestCase):
    def test_only_named_sight_requires_a_restriction_as_well_as_visit(self):
        message = 'Chỉ tham quan Dinh Độc Lập và chọn một trong hai quán đó cho bữa trưa.'
        spec = _spec([_req('r1', 'visit', {'target': 'sight', 'name': 'Dinh Độc Lập'},
                           'tham quan Dinh Độc Lập')], [])
        self.assertTrue(model.named_sight_exclusivity(spec, message))
        spec['requirements'].append(_req('r2', 'only', {'target': 'sight', 'filter': {
            'names': ['Dinh Độc Lập'], 'match': 'any',
        }}, 'Chỉ tham quan Dinh Độc Lập'))
        self.assertEqual(model.named_sight_exclusivity(spec, message), [])

    def test_an_exclusive_time_does_not_restrict_the_sight_list(self):
        message = 'Chỉ ghé Dinh Độc Lập sau 14:00.'
        spec = _spec([_req('r1', 'visit', {'target': 'sight', 'name': 'Dinh Độc Lập', 'start_after': '14:00'},
                           message)], [])
        self.assertEqual(model.named_sight_exclusivity(spec, message), [])


class NameResolutionTest(unittest.TestCase):
    def test_unaccented_name_finds_the_place(self):
        hits, _ = resolve_name(store(), 'Dinh Doc Lap', 'sightseeing')
        self.assertEqual([p.name for p in hits], ['Dinh Độc Lập'])

    def test_role_of_the_requirement_filters_namesakes(self):
        hits, _ = resolve_name(store(), 'Suối Tiên', 'sightseeing')
        self.assertTrue(hits)
        self.assertTrue(all(p.role == 'sightseeing' for p in hits))

    def test_best_match_prefers_the_place_the_words_name(self):
        hits, _ = resolve_name(store(), 'Bạch Đằng', 'sightseeing')
        self.assertEqual(best_match('Bạch Đằng', hits).name, 'Công viên Bến Bạch Đằng')
        hits, _ = resolve_name(store(), 'Đầm Sen', 'sightseeing')
        self.assertEqual(best_match('Đầm Sen', hits).name, 'Đầm Sen – Công viên Văn hóa và Công viên Nước')


class BuiltinNewTagTest(unittest.TestCase):
    def test_dish_group_written_as_new_tag(self):
        spec = _spec([_req('r1', 'count', {'target': 'meal', 'op': '>=', 'k': 1, 'filter': {'new_tags': [
            {'key': 'mon_hoa', 'vi': ['món Hoa'], 'definition': 'Món ăn kiểu người Hoa.'}]}}, 'một bữa món hoa')],
            ['Đi 2 ngày, 2 người lớn'])
        model.fold_builtin_new_tags(spec, store())
        flt = spec['requirements'][0]['params']['filter']
        self.assertEqual((flt['dishes'], flt['new_tags']), (['món hoa'], []))

    def test_hotel_tag_written_as_new_tag(self):
        spec = _spec([_req('r1', 'count', {'target': 'hotel', 'op': '>=', 'k': 1, 'filter': {'new_tags': [
            {'key': 'phong_co_bep', 'vi': ['phòng có bếp', 'bếp'], 'definition': 'Phòng có bếp.'}]}}, 'phòng có bếp')],
            ['Đi 2 ngày, 2 người lớn'])
        model.fold_builtin_new_tags(spec, store())
        self.assertEqual(spec['requirements'][0]['params']['filter']['tags'], ['bep'])

    def test_narrower_new_tag_is_kept(self):
        nt = {'key': 'quan_co_san_vuon_rong', 'vi': ['quán có sân vườn rộng'], 'definition': 'Quán có sân vườn rộng.'}
        spec = _spec([_req('r1', 'count', {'target': 'meal', 'op': '>=', 'k': 1, 'filter': {'new_tags': [nt]}},
                           'quán có sân vườn rộng')], ['Đi 2 ngày, 2 người lớn'])
        model.fold_builtin_new_tags(spec, store())
        self.assertEqual(spec['requirements'][0]['params']['filter']['new_tags'], [nt])


class ValidatorRepairTest(unittest.TestCase):
    MSG = 'Đi 2 ngày, 2 người lớn. Bỏ qua mấy chỗ ồn ào. Ngày 2 về trước 20:00.'

    def test_avoid_with_empty_filter_is_rejected(self):
        spec = _spec([_req('r1', 'avoid', {'target': 'sight', 'filter': {}}, 'Bỏ qua mấy chỗ ồn ào')],
                     ['Đi 2 ngày, 2 người lớn'])
        errors = model.validate(spec, self.MSG, store())
        self.assertTrue(any('avoid needs a filter' in e for e in errors), errors)

    def test_clock_only_custom_is_rejected(self):
        spec = _spec([_req('r1', 'custom', {'expr': "return_time(2) <= '20:00'"}, 'Ngày 2 về trước 20:00')],
                     ['Đi 2 ngày, 2 người lớn'])
        errors = model.validate(spec, self.MSG, store())
        self.assertTrue(any('custom only bounds clock times' in e for e in errors), errors)

    def test_conditional_custom_is_accepted(self):
        expr = "count(day(meals, 2), meal(x) == 'breakfast') == 0 or count(day(sightseeing, 2)) >= 2"
        self.assertFalse(model.time_only_custom(expr))

    def test_one_zone_visit_forbids_the_other(self):
        spec = _spec([_req('r1', 'visit', {'target': 'sight', 'name': 'Đầm Sen', 'zones': ['khu_kho']}, 'x')], [])
        model.normalize(spec)
        self.assertEqual(spec['requirements'][0]['params']['forbid_zones'], ['khu_nuoc'])
        spec = _spec([_req('r1', 'visit', {'target': 'sight', 'name': 'Đầm Sen',
                                           'zones': ['khu_kho', 'khu_nuoc']}, 'x')], [])
        model.normalize(spec)
        self.assertFalse(spec['requirements'][0]['params'].get('forbid_zones'))


class QuoteAlignTest(unittest.TestCase):
    MSG = 'Minh can lich o sg trong ngay, ghé khu khô Đầm Sen vào ngày 1 nha, tránh chợ.'

    def test_exact_quote_unchanged(self):
        self.assertEqual(model.align_quote('tránh chợ', self.MSG), 'tránh chợ')

    def test_lost_accents_and_dropped_word_are_realigned(self):
        self.assertEqual(model.align_quote('ghe khu kho Dam Sen vao ngay 1', self.MSG), 'ghé khu khô Đầm Sen vào ngày 1')
        self.assertEqual(model.align_quote('ghé khu khô Đầm Sen ngày 1', self.MSG), 'ghé khu khô Đầm Sen vào ngày 1')

    def test_unrelated_quote_is_not_invented(self):
        self.assertIsNone(model.align_quote('đi Landmark 81', self.MSG))


if __name__ == '__main__':
    unittest.main()
