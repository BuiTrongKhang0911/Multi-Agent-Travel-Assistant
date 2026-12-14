import unittest
from unittest.mock import Mock, patch

from app.repositories.pois import MongoPoiRepository
from app.repositories.typesense_search import text_ids


class TextCandidatesTest(unittest.TestCase):
    @patch('app.repositories.typesense_search.text_terms', return_value=['ca', 'phe'])
    @patch('app.repositories.typesense_search.client')
    def test_read_all_pages_before_selection(self, client, terms):
        ids = [f'{n:024x}' for n in range(205)]
        responses = [{'collection_name': 'index'}] + [
            {'found': len(ids), 'hits': [{'document': {'id': key}} for key in ids[start:start+100]]}
            for start in (0, 100, 200)
        ]
        get = client.return_value.get
        get.return_value.raise_for_status.return_value.json.side_effect = responses
        self.assertEqual(text_ids('cà phê'), set(ids))
        self.assertEqual(get.call_count, 4)

    @patch('app.repositories.typesense_search.text_terms', return_value=['abc'])
    @patch('app.repositories.typesense_search.client')
    def test_incomplete_page_is_not_a_valid_result(self, client, terms):
        client.return_value.get.return_value.raise_for_status.return_value.json.side_effect = [
            {'collection_name': 'index'}, {'found': 102, 'hits': []}]
        with self.assertRaises(RuntimeError):
            text_ids('abc')

    @patch('app.repositories.typesense_search.text_ids')
    def test_intersection_preserves_mongo_constraints(self, search):
        a, b, c = [f'{n:024x}' for n in range(3)]
        search.return_value = {a, b}
        repo = MongoPoiRepository({'pois': Mock(), 'tags': Mock()})
        repo.pages = Mock(return_value=[['page']])
        options = dict(role='food', city='Ho Chi Minh City', origin=(10.77, 106.69),
                       radius=2000, geometry={'type': 'Polygon'}, projection={'rating': 1})
        self.assertEqual(list(repo.text_pages('coffee', ids={b, c}, **options)), [['page']])
        repo.pages.assert_called_once_with(ids={b}, **options)
        self.assertEqual(list(repo.text_pages('coffee', ids={c})), [])
        self.assertEqual(list(repo.text_pages('coffee', ids=set())), [])
        repo.pages.assert_called_once()
