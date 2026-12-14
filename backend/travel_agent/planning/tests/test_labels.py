import unittest

from travel_agent.planning.tests import helpers
from travel_agent.planning.tests.helpers import FakeLLM, run, store

from travel_agent.planning.candidates import select
from travel_agent.shared.labels import tagging as labels


def _new_tag(key='co_cay_xanh', definition='Không gian có nhiều cây xanh.'):
    return {'key': key, 'name_vi': 'có cây xanh', 'vi': [key.replace('_', ' ')], 'definition': definition}


class NewTagTest(unittest.TestCase):
    def setUp(self):
        helpers.reset_runtime()
        self.s = store()
        self.pool = self.s.by_role('sightseeing', schedulable=False)
        self.d_ids = {p.id for p in self.pool[::7]}          # deterministic "true" set

    def label(self, item):
        return 'D' if item['_id'] in self.d_ids else 'U'

    def test_every_poi_of_the_role_is_labelled(self):
        llm = FakeLLM(self.label)
        key = run(labels.ensure_tag(self.s, llm, 'sight', _new_tag()))
        records = {p.id: p.labels.get(key) for p in self.pool}
        self.assertTrue(all(v in ('D', 'S', 'U') for v in records.values()), records)
        self.assertEqual({pid for pid, v in records.items() if v == 'D'}, self.d_ids)
        self.assertEqual(self.s.runtime_tags[key]['coverage'], 'full')
        self.assertGreaterEqual(sum(c.startswith('label_new_tag') for c in llm.calls), -(-len(self.pool) // 50))

    def test_reuse_does_not_call_gemini_again(self):
        run(labels.ensure_tag(self.s, FakeLLM(self.label), 'sight', _new_tag()))
        llm = FakeLLM(self.label)
        run(labels.ensure_tag(self.s, llm, 'sight', _new_tag()))
        self.assertEqual(llm.calls, [])

    def test_same_definition_reuses_labels_with_different_synonyms(self):
        first = run(labels.ensure_tag(self.s, FakeLLM(self.label), 'sight', _new_tag()))
        llm = FakeLLM(self.label)
        synonym = {**_new_tag('nhieu_cay'), 'name_vi': 'nhiều cây xanh', 'vi': ['nhiều cây']}
        second = run(labels.ensure_tag(self.s, llm, 'sight', synonym))
        self.assertEqual(first, second)
        self.assertEqual(llm.calls, [])
        self.assertEqual(self.s.runtime_tags[first]['name_vi'], 'có cây xanh')

    def test_unanswered_pois_are_retried_then_unknown(self):
        skipped = {p.id for p in self.pool[:3]}
        retried = {p.id for p in self.pool[3:6]}
        seen = set()

        def label(item):
            if item['_id'] in skipped:
                return None                                   # never answered
            if item['_id'] in retried and item['_id'] not in seen:
                seen.add(item['_id'])
                return None                                   # answered on the retry only
            return self.label(item)
        key = run(labels.ensure_tag(self.s, FakeLLM(label), 'sight', _new_tag()))
        for pid in skipped:
            self.assertEqual(self.s.pois[pid].labels[key], labels.UNKNOWN)
        for pid in retried:
            self.assertIn(self.s.pois[pid].labels[key], ('D', 'U'))

    def test_d_without_verbatim_evidence_or_agreement_becomes_s(self):
        ids = list(self.d_ids)
        bad_quote, disagree = ids[0], ids[1]
        llm = FakeLLM(self.label, evidence=lambda item: 'invented quote' if item['_id'] == bad_quote else item['name'],
                      check=lambda item: item['_id'] != disagree)
        key = run(labels.ensure_tag(self.s, llm, 'sight', _new_tag()))
        self.assertEqual(self.s.pois[bad_quote].labels[key], 'S')
        self.assertEqual(self.s.pois[disagree].labels[key], 'S')
        self.assertEqual(self.s.pois[ids[2]].labels[key], 'D')

    def test_same_key_with_another_definition_gets_its_own_labels(self):
        first = run(labels.ensure_tag(self.s, FakeLLM(self.label), 'sight', _new_tag()))
        other = run(labels.ensure_tag(self.s, FakeLLM(lambda item: 'U'), 'sight',
                                      _new_tag(definition='Có khu vực trồng cây ăn trái.')))
        self.assertNotEqual(first, other)
        self.assertTrue(other.startswith(first + '_'))
        self.assertTrue(any(p.labels.get(first) == 'D' for p in self.pool))
        self.assertFalse(any(p.labels.get(other) == 'D' for p in self.pool))

    def test_avoid_and_only_never_guess_unknown(self):
        skipped = next(iter(self.d_ids))
        key = run(labels.ensure_tag(self.s, FakeLLM(lambda i: None if i['_id'] == skipped else self.label(i)),
                                    'sight', _new_tag()))
        for template in ('avoid', 'only'):
            g = helpers.grounded(helpers.make_spec(1, [{'id': 'r1', 'template': template,
                                                       'params': {'target': 'sight', 'filter': {'tags': [key]}}}]))
            c = select(self.s, g)
            self.assertTrue(str(c.excluded.get(skipped, '')).startswith('unknown_label'), template)
            if template == 'avoid':
                self.assertFalse(any(p.labels.get(key) == 'D' for p in c.sights))
            else:
                self.assertTrue(all(p.labels.get(key) == 'D' for p in c.sights))

    def test_avoid_uses_d_only(self):
        # Isolate avoidance from independent opening-hours and ticket exclusions.
        baseline = select(self.s, helpers.grounded(helpers.make_spec(1, [])))
        eligible = sorted(self.d_ids.difference(baseline.excluded))
        self.assertGreaterEqual(len(eligible), 2)
        s_id = eligible[0]
        key = run(labels.ensure_tag(self.s, FakeLLM(lambda i: 'S' if i['_id'] == s_id else self.label(i)),
                                    'sight', _new_tag()))
        g = helpers.grounded(helpers.make_spec(1, [{'id': 'r1', 'template': 'avoid',
                                                   'params': {'target': 'sight', 'filter': {'tags': [key]}}}]))
        c = select(self.s, g)
        self.assertEqual(self.s.pois[s_id].labels[key], 'S')
        self.assertNotIn(s_id, c.excluded)
        self.assertEqual(c.excluded.get(eligible[1]), 'avoid:r1')

    def test_mongo_assignments_are_merged_not_overwritten(self):
        a = run(labels.ensure_tag(self.s, FakeLLM(self.label), 'sight', _new_tag('nhan_a')))
        b = run(labels.ensure_tag(self.s, FakeLLM(self.label), 'sight', _new_tag('nhan_b', 'Có cây ăn quả.')))
        _, runtime = self.s.label_repository.load()
        pid = self.pool[0].id
        self.assertIn(a, runtime[pid])
        self.assertIn(b, runtime[pid])


class LodgingTagTest(unittest.TestCase):
    def setUp(self):
        helpers.reset_runtime()
        self.s = store()

    def test_room_tag_is_read_from_the_room(self):
        for h in self.s.by_role('lodging'):
            flags = [labels.hotel_tag_ok(self.s, h, 'bua_sang', r) for r in h.rooms]
            if True in flags and False in flags:
                break
        else:
            self.skipTest('no hotel with and without a breakfast room')
        for r, flag in zip(h.rooms, flags):
            self.assertEqual(flag, labels.room_labels(r).get('bua_sang') == 'D')

    def test_hotel_tag_is_read_from_the_hotel(self):
        h = next(h for h in self.s.by_role('lodging') if h.labels.get('ho_boi') == 'D')
        self.assertTrue(labels.hotel_tag_ok(self.s, h, 'ho_boi', h.rooms[0] if h.rooms else None))
        h = next(h for h in self.s.by_role('lodging') if 'ho_boi' not in h.labels)
        self.assertFalse(labels.hotel_tag_ok(self.s, h, 'ho_boi'))

    def test_runtime_tag_specific_to_room_options(self):
        hotel = next(h for h in self.s.by_role('lodging') if len(h.rooms) >= 2)
        llm = FakeLLM(lambda i: 'D' if i['_id'] == hotel.id else 'U',
                      rooms=lambda i: [0] if i['_id'] == hotel.id else None)
        key = run(labels.ensure_tag(self.s, llm, 'hotel', _new_tag('phong_nhin_bitexco', 'Phòng nhìn ra Bitexco.')))
        self.assertTrue(labels.hotel_tag_ok(self.s, hotel, key, hotel.rooms[0]))
        self.assertFalse(labels.hotel_tag_ok(self.s, hotel, key, hotel.rooms[1]))
        copy_of_room = {**hotel.rooms[0], 'amount': 1}       # plans carry copies of the room dict
        self.assertTrue(labels.hotel_tag_ok(self.s, hotel, key, copy_of_room))


if __name__ == '__main__':
    unittest.main()
