"""Shared paths for standalone experiment processes."""
from hashlib import sha256
import json
from pathlib import Path

EXPERIMENTS = Path(__file__).resolve().parent
DATA = EXPERIMENTS / 'data'


def output_path(path):
    path = Path(path).resolve()
    for suite in ('E2E_benchmark', 'planning_basline'):
        for folder in (EXPERIMENTS / suite).iterdir():
            if path.is_relative_to((folder / 'result').resolve()):
                raise ValueError(f'Published results are read-only. Choose another --out: {path}')
    return path


def input_path(name):
    # Published manifests retain the original backend paths for provenance.
    if name.startswith('backend/data/'):
        return DATA / Path(name).name
    return EXPERIMENTS.parent / name


def bind_snapshot(env_file):
    """Configure this standalone process before agents import paths or cache data."""
    directory = DATA
    required = {'pois.mongo.jsonl', 'labels.mongo.jsonl', 'tags.mongo.jsonl',
                'travel_matrix.json', 'hcm_administrative_boundaries.jsonl'}
    files = json.loads((directory / 'manifest.json').read_bytes())['files']
    hashes = {}
    for name in sorted(required):
        path = directory / name
        if not path.is_file() or sha256(path.read_bytes()).hexdigest() != files.get(name, {}).get('sha256'):
            raise ValueError(f'Missing or modified benchmark snapshot: {path}')
        hashes[name] = files[name]['sha256']

    from travel_agent import paths
    paths.env_path = lambda: env_file
    paths.POI_CATALOGUE = directory / 'pois.mongo.jsonl'
    paths.HCM_BOUNDARIES = directory / 'hcm_administrative_boundaries.jsonl'
    from travel_agent.planning import config
    from travel_agent.shared.labels import catalogue
    # The offline definition loader appends data/labels.mongo.jsonl to its root.
    catalogue.BACKEND_ROOT = directory.parent
    config.TRAVEL_MATRIX_FILE = directory / 'travel_matrix.json'
    return hashes
