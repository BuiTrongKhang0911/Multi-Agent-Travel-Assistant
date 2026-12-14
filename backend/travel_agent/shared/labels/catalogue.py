"""Read curated definitions once per process. Runtime labels are refreshed separately."""
from functools import lru_cache
from bson import json_util

from travel_agent.paths import BACKEND_ROOT


@lru_cache(maxsize=1)
def snapshot_definitions():
    """Portable data for offline fixtures and bootstrap only."""
    path = BACKEND_ROOT / 'data' / 'labels.mongo.jsonl'
    return tuple(json_util.loads(line) for line in path.read_bytes().splitlines() if line.strip())


def catalogue(rows):
    roles = {'food': {}, 'sightseeing': {}, 'lodging': {}}
    for item in rows:
        if item['origin'] != 'base' or item['role'] not in roles:
            continue
        role = roles[item['role']]
        key = item['key']
        if key in role:
            raise ValueError(f'Duplicate base label {key}')
        # Keep exceptional historical assignments outside the planner taxonomy.
        if item['role'] == 'sightseeing' and 'group' not in item:
            continue
        role[key] = item
    if not all(roles.values()):
        raise RuntimeError('Missing base labels. Restore the MongoDB catalogue first.')
    return roles


@lru_cache(maxsize=1)
def offline_catalogue():
    return catalogue(snapshot_definitions())
