import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from travel_agent.shared.labels.schema import attach_base, room_ids, split_catalogue
from travel_agent.shared.labels.tagging import _item, _label_batch


class StorageTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.hotel = {'_id': 'hotel', 'planning_role': 'lodging',
                      'labels': [{'tag': 'wifi', 'relation': 'D'}],
                      'costs': [
                          {'type': 'room', 'amount': price, 'currency_code': 'VND',
                           'room': {'capacity_adults': 2, 'facilities': [facility],
                                    'labels': [{'tag': facility, 'relation': 'D', 'evidence': facility}]}}
                          for price, facility in [(None, 'a'), (100, 'bathtub'), (200, 'b')]]}
        self.assignment = {'_id': 'test', 'tag': 'bath', 'poi_id': 'hotel',
                           'relation': 'D', 'rooms': [0]}

    def split(self):
        return split_catalogue([self.hotel], [{'_id': 'bath'}], [self.assignment])

    def test_room_mapping_survives_reorder(self):
        rows = self.split()
        poi = rows['pois'][0]
        self.assertNotIn('labels', poi)
        self.assertEqual(rows['tags'][-1]['rooms'], [room_ids(poi)[0]])
        self.assertEqual(room_ids(poi)[0], poi['costs'][1]['room']['room_id'])
        poi['costs'][1:] = reversed(poi['costs'][1:])
        assignments = Mock()
        assignments.find.return_value = rows['tags'][:-1]
        attach_base([{'poi': poi}], assignments)
        self.assertEqual(poi['labels'], self.hotel['labels'])
        self.assertEqual(poi['costs'][2]['room']['labels'], self.hotel['costs'][1]['room']['labels'])
        self.assertEqual(rows['tags'][-1]['rooms'], [room_ids(poi)[1]])

    def test_invalid_room_rejected(self):
        for idx in (-1, 2, True):
            self.assignment['rooms'] = [idx]
            with self.assertRaises(ValueError):
                self.split()

    async def test_new_tag_room_facilities(self):
        item = _item(SimpleNamespace(id='hotel', name='Hotel', category='hotel',
                                     raw=self.hotel, rooms=self.hotel['costs'][1:]), True)
        answer = {'_id': 'hotel', 'relation': 'D', 'rooms': [0], 'evidence': 'bathtub'}
        model = AsyncMock()
        model.json.return_value = {'labels': [answer]}
        result = await _label_batch(model, 'bath', [item], True, 'bath')
        self.assertEqual(result['hotel'], {'relation': 'D', 'rooms': [0]})
        answer['rooms'] = [99]
        self.assertEqual(await _label_batch(model, 'bath', [item], True, 'bath'), {})
