from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from travel_agent.planning.kb import areas
from travel_agent.shared.labels import tagging as labels
from travel_agent.planning.pipeline import run_turn
from travel_agent.planning.spec import model
from travel_agent.planning.tests.helpers import FakeLLM, grounded, make_spec, run, store
from travel_agent.planning.verify import requirement


def hotel_request(name):
    return {'id': 'r1', 'template': 'count', 'source_text': f'Ở khách sạn trong {name}',
            'params': {'target': 'hotel', 'filter': {'area': {'level': 'district', 'name': name}},
                       'op': '>=', 'k': 1}}


class AdministrativeAreaTests(unittest.TestCase):
    def test_aliases_identify_the_same_polygon(self):
        reference = areas.resolve('district', 'Quận 1')
        for query in ('Quận Một', 'Quận Nhất', 'quan mot', 'Q1', 'District 1'):
            self.assertIs(areas.resolve('district', query), reference)
        self.assertIs(areas.resolve('district', 'quận ba'), areas.resolve('district', 'Quận 3'))
        self.assertIs(areas.resolve('district', 'Q. Tân Bình'), areas.resolve('district', 'Quận Tân Bình'))
        self.assertIs(areas.resolve('ward', 'P. Bến Thành'), areas.resolve('ward', 'Phường Bến Thành'))
        self.assertIsNone(areas.resolve('ward', 'Phường Bến Thành cũ'))
        self.assertIsNone(areas.resolve('ward', 'Phường Bến Thah'))
        self.assertIn('Phường Bến Thành', areas.suggestions('ward', 'Phường Bến Thah'))

    def test_geometry_filters_lodging_without_a_district_field(self):
        req = hotel_request('Quận Nhất')
        spec = make_spec(2, [req])
        db = store()
        inside = next(p for p in db.by_role('lodging') if p.name == 'Hải Sơn Hotel')
        outside = next(p for p in db.by_role('lodging') if p.name == 'New Pacific Hotel')
        self.assertFalse(inside.raw.get('district'))
        self.assertEqual(model.validate(spec, req['source_text'], db), [])
        g = grounded(spec)
        self.assertGreater(g.support['r1']['matching'], 0)
        flt = req['params']['filter']
        self.assertTrue(labels.matches(db, 'hotel', inside, flt))
        self.assertFalse(labels.matches(db, 'hotel', outside, flt))
        self.assertFalse(labels.matches(db, 'hotel', inside, {**flt, 'names': [outside.name]},
                                        resolved={outside.name: [outside.id]}))
        for poi, expected in ((inside, 'pass'), (outside, 'fail')):
            plan = {'days': [], 'hotel': {'poi_id': poi.id, 'room': poi.rooms[0]}}
            self.assertEqual(requirement(db, g, plan, spec['requirements'][0])['status'], expected)

    def test_unknown_boundary_asks_instead_of_using_a_similar_ward(self):
        req = hotel_request('Quận 99')
        spec = make_spec(2, [req])
        llm = FakeLLM(lambda _: 'U', spec=spec)
        with TemporaryDirectory() as directory:
            path = Path(directory)
            summary, _ = run(run_turn(req['source_text'], path, store=store(), llm=llm, prefetch_routes=False))
            self.assertEqual(summary['status'], 'asked_user')
            self.assertEqual(summary['missing'], ['area'])
            self.assertIn('Quận 99', (path / 'response.md').read_text(encoding='utf-8'))
        self.assertEqual(llm.calls, ['parse_spec'])
