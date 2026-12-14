import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from bson import ObjectId

from scripts.export_mongo import export
from scripts.import_pois import snapshot


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        poi = ObjectId()
        self.rows = {
            'pois': [{'_id': poi, 'city': 'Ho Chi Minh City', 'canonical_name': 'Quán phở'}],
            'labels': [{'_id': 'base:food:phở', 'origin': 'base'}],
            'tags': [{'_id': 'assignment', 'poi_id': str(poi), 'label_id': 'base:food:phở'}],
        }
        self.db = Mock()
        self.db.labels.find_one.return_value = None
        self.db.__getitem__ = Mock(side_effect=lambda name: Mock(find=lambda query: self.rows[name]))

    def test_export_preserves_ids_and_unicode(self):
        export(self.db, self.directory)
        self.assertEqual(snapshot(self.directory), self.rows)

    def test_invalid_export_preserves_previous_snapshot(self):
        export(self.db, self.directory)
        previous = snapshot(self.directory)
        self.rows['tags'][0]['poi_id'] = str(ObjectId())
        with self.assertRaisesRegex(ValueError, 'Orphan tag'):
            export(self.db, self.directory)
        self.assertEqual(snapshot(self.directory), previous)
