"""Persist shared runtime tags and POI assignments in MongoDB."""

import asyncio
from collections import Counter
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from uuid import uuid4

from itertools import islice

from bson import ObjectId
from .schema import room_ids
from .catalogue import catalogue
from pymongo import ReplaceOne
from pymongo.errors import DuplicateKeyError

from travel_agent.mongo import mongo_database

LEASE_DURATION = timedelta(seconds=90)


class MongoLabelRepository:
    def __init__(self, database):
        self.tags = database['labels']
        self.assignments = database['tags']
        self.pois = database['pois']
        self.locks = self.tags

    @lru_cache(maxsize=1)
    def base_labels(self):
        return catalogue(self.tags.find({'origin': 'base'}))

    def load(self, poi_ids=None):
        """Return tag metadata and just the requested POIs' runtime assignments."""
        taxonomy = {row.pop('_id'): row for row in self.tags.find({'origin': 'runtime'}, {'assignments': 0})}
        runtime = {}
        ids = set(poi_ids) if poi_ids is not None else None
        if ids is not None and not ids:
            return taxonomy, runtime
        query = {'poi_id': {'$in': list(ids)}} if ids is not None else {}
        query['origin'] = 'runtime'
        scoped = []
        for row in self.assignments.find(query):
            pid, key = row['poi_id'], row['tag']
            if key not in taxonomy:
                continue
            runtime.setdefault(pid, {})[key] = row['relation']
            if row.get('rooms'):
                scoped.append(row)
        if scoped:
            mapping = self._room_ids({row['poi_id'] for row in scoped})
            for row in scoped:
                pid, key = row['poi_id'], row['tag']
                options = mapping.get(pid, [])
                for rid in row['rooms']:
                    if rid in options:
                        runtime.setdefault(f'{pid}#r{options.index(rid)}', {})[key] = 'D'
                    else:
                        raise ValueError(f'Unknown room {rid} in {pid}')
        legacy = [key for key, info in taxonomy.items() if info.get('storage') != 'separate_assignments']
        for document in self.tags.find({'_id': {'$in': legacy}}, {'assignments': 1}):
            key = document['_id']
            for item in document.get('assignments', ()):
                pid = item['poi_id']
                if ids is not None and pid not in ids:
                    continue
                ref = f"{pid}#r{item['room_index']}" if 'room_index' in item else pid
                runtime.setdefault(ref, {}).setdefault(key, item['relation'])
        return taxonomy, runtime

    def _room_ids(self, ids):
        rows = self.pois.find({'_id': {'$in': [ObjectId(pid) for pid in ids]}}, {'costs': 1})
        return {str(row['_id']): room_ids(row) for row in rows}

    def role_size(self, role):
        return self.pois.count_documents({'planning_role': role})

    def assignment_counts(self, key):
        counts = Counter()
        rooms = 0
        for row in self.assignments.find({'origin':'runtime', 'tag': key}, {'relation': 1, 'rooms': 1}):
            counts[row['relation']] += 1
            rooms += len(row.get('rooms') or [])
        return counts, rooms

    def remaining_batches(self, key, role, size):
        fields = {'canonical_name': 1, 'category': 1, 'description': 1, 'facilities': 1, 'activities': 1}
        if role == 'lodging':
            fields['costs'] = 1
        with self.pois.find({'planning_role': role}, fields, batch_size=size).sort('_id', 1) as cursor:
            while rows := list(islice(cursor, size)):
                ids = [str(poi['_id']) for poi in rows]
                known = {row['poi_id'] for row in self.assignments.find(
                    {'origin':'runtime', 'tag': key, 'poi_id': {'$in': ids}, 'relation': {'$in': ['D', 'S', 'U']}},
                    {'poi_id': 1},
                )}
                batch = [(pid, row) for row, pid in zip(rows, ids) if pid not in known]
                if batch:
                    yield batch

    def _renew(self, owner):
        now = datetime.now(timezone.utc)
        return bool(self.locks.update_one(
            {'_id': '__lease:catalogue', 'owner': owner, 'expires_at': {'$gt': now}},
            {'$set': {'expires_at': now + LEASE_DURATION}},
        ).matched_count)

    def _acquire(self, owner):
        now = datetime.now(timezone.utc)
        try:
            result = self.locks.update_one(
                {'_id': '__lease:catalogue', 'expires_at': {'$lte': now}},
                {'$set': {'owner': owner, 'expires_at': now + LEASE_DURATION}},
                upsert=True,
            )
        except DuplicateKeyError:
            return False
        return bool(result.matched_count or result.upserted_id)

    async def _keep_lease(self, owner):
        while True:
            await asyncio.sleep(30)
            if not await asyncio.to_thread(self._renew, owner):
                return

    @asynccontextmanager
    async def turn(self):
        """Serialize whole-catalogue label jobs across agents and processes."""
        owner = uuid4().hex
        while not self._acquire(owner):
            await asyncio.sleep(0.25)
        heartbeat = asyncio.create_task(self._keep_lease(owner))
        try:
            yield owner
        finally:
            heartbeat.cancel()
            try:
                with suppress(asyncio.CancelledError):
                    await heartbeat
            finally:
                self.locks.delete_one({'_id': '__lease:catalogue', 'owner': owner})

    def _require_lease(self, owner):
        if not self._renew(owner):
            raise RuntimeError('The runtime labelling job lost its MongoDB lease.')

    def migrate_tag(self, key, *, owner):
        """Move an old embedded assignment array into indexed POI rows."""
        self._require_lease(owner)
        old = self.tags.find_one({'_id': key, 'storage': {'$ne': 'separate_assignments'}}, {'assignments': 1})
        if old is None:
            return
        records = {}
        for row in old.get('assignments', ()):
            pid = row['poi_id']
            ref = f"{pid}#r{row['room_index']}" if 'room_index' in row else pid
            records[ref] = row['relation']
        self.save_batch(key, records, owner=owner)
        self.tags.update_one({'_id': key}, {
            '$set': {'storage': 'separate_assignments'}, '$unset': {'assignments': ''},
        })

    def save_batch(self, key, labels_by_id, *, owner):
        self._require_lease(owner)
        records = {
            pid: {'origin':'runtime', 'label_id':key, 'tag': key, 'poi_id': pid, 'relation': relation, 'rooms': []}
            for pid, relation in labels_by_id.items() if '#r' not in pid
        }
        scoped = {ref.partition('#r')[0] for ref in labels_by_id if '#r' in ref}
        mapping = self._room_ids(scoped) if scoped else {}
        for ref in labels_by_id:
            pid, marker, room = ref.partition('#r')
            if marker and pid in records:
                records[pid]['rooms'].append(mapping[pid][int(room)])
        if records:
            self.assignments.bulk_write([
                ReplaceOne({'_id': {'tag': key, 'poi_id': pid}}, row, upsert=True)
                for pid, row in records.items()
            ], ordered=False)

    def start(self, key, info, *, owner):
        self.migrate_tag(key, owner=owner)
        self._require_lease(owner)
        self.tags.update_one({'_id': key}, {'$set': {
            **info, 'origin':'runtime', 'coverage': 'partial', 'storage': 'separate_assignments',
        }}, upsert=True)

    def finish(self, key, info, *, owner):
        self._require_lease(owner)
        self.tags.update_one({'_id': key}, {'$set': info})


@lru_cache(maxsize=1)
def mongo_label_repository():
    return MongoLabelRepository(mongo_database())
