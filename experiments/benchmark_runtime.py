"""Shared paths for standalone experiment processes."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path

EXPERIMENTS = Path(__file__).resolve().parent
DATA = EXPERIMENTS / 'data'


def output_path(path, *, suite=None, resume=False):
    """Start a fresh default result tree or continue a locally initialized run."""
    path = Path(path).resolve()
    # Reject writes even for custom --out, offline regrading and cache exports.
    suites = ('E2E_benchmark/single_agent', 'E2E_benchmark/multi_task',
              'E2E_benchmark/multi_turn', 'planning_basline/LLM_Modulo',
              'planning_basline/React_one-shot', 'LLM_Judge_benchmark')
    for name in suites:
        frozen = (EXPERIMENTS / name / 'result').resolve()
        if path.is_relative_to(frozen) or frozen.is_relative_to(path):
            raise ValueError(f'Published results are read-only. Choose another --out: {path}')
    if suite is not None and path == Path(suite).resolve() / 'result_local':
        marker = path / 'cache' / 'local-run'
        if resume and marker.is_file():
            return path
        if path.exists() and any(path.iterdir()):
            stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
            backup = path.parent / 'runs' / 'backups' / stamp
            backup.parent.mkdir(parents=True, exist_ok=True)
            path.rename(backup)
            print(f'Previous results preserved in {backup}', flush=True)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.touch()
        return path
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
