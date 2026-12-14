"""Offline: build state/travel_matrix.json for every schedulable POI with the OSRM Table API.

    python -m travel_agent.planning.kb.build_matrix

Requests blocks of BLOCK x BLOCK coordinates and stitches them into one matrix. Run on your own OSRM server
for ~800 POIs; the public demo server is rate limited (use --sleep).
"""
from __future__ import annotations

import argparse
import json
import time
from tempfile import NamedTemporaryFile

import httpx

from travel_agent.planning import config
from travel_agent.planning.kb.store import get_store
from travel_agent.planning.kb.travel import KAGGLE_URL

BLOCK = 80


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base-url', default=KAGGLE_URL)
    parser.add_argument('--sleep', type=float, default=1.2)
    args = parser.parse_args()
    base_url = args.base_url.rstrip('/')
    store = get_store()
    nodes = [p for p in store.pois.values() if p.role in ('sightseeing', 'food', 'lodging') and p.lat is not None and p.lon is not None]
    n = len(nodes)
    dur = [[None] * n for _ in range(n)]
    dist = [[None] * n for _ in range(n)]
    with httpx.Client(timeout=120, headers={'User-Agent': 'planningv2-matrix/0.1', 'ngrok-skip-browser-warning': '1'}) as client:
        for i0 in range(0, n, BLOCK):
            for j0 in range(0, n, BLOCK):
                src, dst = nodes[i0:i0 + BLOCK], nodes[j0:j0 + BLOCK]
                both = src + dst
                coords = ';'.join(f'{p.lon},{p.lat}' for p in both)
                sources = ';'.join(str(k) for k in range(len(src)))
                dests = ';'.join(str(len(src) + k) for k in range(len(dst)))
                url = f'{base_url}/table/v1/driving/{coords}?sources={sources}&destinations={dests}&annotations=duration,distance'
                r = client.get(url)
                r.raise_for_status()
                body = r.json()
                if body.get('code') != 'Ok':
                    raise RuntimeError(f'OSRM block {i0}-{j0}: {body.get("code")}')
                for a, row in enumerate(body['durations']):
                    for b, v in enumerate(row):
                        dur[i0 + a][j0 + b] = v
                        dist[i0 + a][j0 + b] = body['distances'][a][b]
                print(f'block {i0}-{j0} done', flush=True)
                time.sleep(args.sleep)
    config.STATE_DIR.mkdir(parents=True, exist_ok=True)
    matrix = {'index': {p.id: k for k, p in enumerate(nodes)}, 'duration_s': dur, 'distance_m': dist,
              'base_url': base_url, 'built_at': time.strftime('%Y-%m-%d')}
    with NamedTemporaryFile(mode='w', encoding='utf-8', dir=config.STATE_DIR, delete=False) as handle:
        temp = config.STATE_DIR / handle.name
        try:
            json.dump(matrix, handle)
        except BaseException:
            handle.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        temp.replace(config.TRAVEL_MATRIX_FILE)
    finally:
        temp.unlink(missing_ok=True)
    print('wrote', config.TRAVEL_MATRIX_FILE)


if __name__ == '__main__':
    main()
