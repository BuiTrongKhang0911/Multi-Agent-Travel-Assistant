import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy

from travel_agent.paths import BACKEND_ROOT
from travel_agent.recommendation.retriever.data_loader import HCMC_SCOPE, read_poi_rows


def fixture_records():
    path = BACKEND_ROOT / "data" / "pois.mongo.jsonl"
    return [dict(row, _source_scope=HCMC_SCOPE) for row in read_poi_rows(path, path.read_bytes())]


class MemoryLabelRepository:
    def __init__(self):
        self.tags = {}
        self.assignments = {}
        self.lock = asyncio.Lock()

    def load(self, poi_ids=None):
        return deepcopy((self.tags, self.assignments))

    @asynccontextmanager
    async def turn(self):
        async with self.lock:
            yield None

    def save(self, key, info, labels_by_id, *, owner):
        self.tags[key] = deepcopy(info)
        for poi_id, relation in labels_by_id.items():
            self.assignments.setdefault(poi_id, {})[key] = relation

    def clear(self):
        self.tags.clear()
        self.assignments.clear()
