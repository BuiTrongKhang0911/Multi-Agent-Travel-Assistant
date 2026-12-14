"""Travel minutes and distance between POIs.

Source order: precomputed matrix (state/travel_matrix.json, built offline by kb/build_matrix.py from OSRM)
-> straight-line distance x ROAD_FACTOR at the bucket speed. The solver uses one value per arc (the
'average' bucket by default); the verifier reports the bucket-specific estimate so peak-hour risk is visible.
"""
from __future__ import annotations

import json
import math
from functools import lru_cache

from travel_agent.planning import config
from travel_agent.poi_identity import canonical_poi_id

_MATRIX = None
REQUIRE_OSRM = False


class MissingRouteError(RuntimeError):
    pass


def _load():
    global _MATRIX
    if _MATRIX is None:
        _MATRIX = (json.loads(config.TRAVEL_MATRIX_FILE.read_text(encoding='utf-8'))
                   if config.TRAVEL_MATRIX_FILE.exists() else {'index': {}, 'duration_s': [], 'distance_m': []})
        index = _MATRIX['index']
        for old_id, position in list(index.items()):
            new_id = canonical_poi_id(old_id)
            if new_id != old_id:
                index.setdefault(new_id, position)
    return _MATRIX


def haversine_km(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371.0088 * 2 * math.asin(math.sqrt(min(1., h)))


KAGGLE_URL = 'https://overlofty-rufina-inferentially.ngrok-free.dev'      # same private server as planning v1
PUBLIC_URL = 'https://routing.openstreetmap.de/routed-car'
_RUNTIME = {}          # (a_id, b_id) -> (seconds, metres) fetched for the current candidate set
ROUTING_INFO = {'backend': None, 'pairs': 0, 'error': None}


def prefetch(pois, *, timeout=60):
    """Fetch one OSRM table for the candidate POIs (private Kaggle server, then public), never mixing graphs."""
    import httpx
    pois = list({p.id: p for p in pois}.values())
    missing = [p for p in pois if p.id not in _load()['index']]
    if len(missing) < 2:
        return ROUTING_INFO
    if all((a.id, b.id) in _RUNTIME for a in pois for b in pois if a.id != b.id):
        return ROUTING_INFO               # same candidate set as the previous run (e.g. weight sweeps)
    coords = ';'.join(f'{p.lon},{p.lat}' for p in pois)
    headers = {'User-Agent': 'planningv2/0.1', 'ngrok-skip-browser-warning': '1'}
    for name, base in (('kaggle', KAGGLE_URL), ('public', PUBLIC_URL)):
        try:
            with httpx.Client(timeout=timeout, headers=headers) as client:
                r = client.get(f'{base}/table/v1/driving/{coords}?annotations=duration,distance')
            body = r.json() if r.status_code == 200 else {}
            if body.get('code') != 'Ok':
                raise ValueError(f'HTTP {r.status_code} {body.get("code")}')
        except Exception as exc:            # try the next backend for the whole table
            ROUTING_INFO['error'] = f'{name}: {type(exc).__name__} {str(exc)[:120]}'
            continue
        _RUNTIME.clear()
        leg.cache_clear()
        for i, a in enumerate(pois):
            for j, b in enumerate(pois):
                if body['durations'][i][j] is not None:
                    _RUNTIME[(a.id, b.id)] = (body['durations'][i][j], body['distances'][i][j])
        ROUTING_INFO.update(backend=name, pairs=len(_RUNTIME), error=None)
        return ROUTING_INFO
    ROUTING_INFO['backend'] = 'haversine_estimate'
    return ROUTING_INFO


def bucket_of(minute):
    for name, lo, hi in config.BUCKETS:
        if lo <= minute % 1440 < hi:
            return name
    return 'night'


@lru_cache(maxsize=200_000)
def leg(a_id, a_ll, b_id, b_ll, bucket='average'):
    """(minutes, km) by car including pickup; 0 for the same place."""
    if a_id == b_id:
        return 0, 0.0
    m = _load()
    ia, ib = m['index'].get(a_id), m['index'].get(b_id)
    speed_ratio = config.SPEED_KMH['average'] / config.SPEED_KMH.get(bucket, config.SPEED_KMH['average'])
    if (a_id, b_id) in _RUNTIME:
        seconds, metres = _RUNTIME[(a_id, b_id)]
        minutes, km = seconds / 60 * speed_ratio, metres / 1000
    elif (ia is not None and ib is not None and m['duration_s'][ia][ib] is not None
          and m['distance_m'][ia][ib] is not None):
        minutes = m['duration_s'][ia][ib] / 60 * speed_ratio
        km = m['distance_m'][ia][ib] / 1000
    elif REQUIRE_OSRM:
        raise MissingRouteError(f'OSRM matrix has no route from {a_id} to {b_id}')
    else:
        km = haversine_km(a_ll, b_ll) * config.ROAD_FACTOR
        minutes = km / config.SPEED_KMH.get(bucket, config.SPEED_KMH['average']) * 60
    return int(math.ceil(minutes + config.PICKUP_MINUTES)), round(km, 3)


def between(a, b, bucket='average'):
    return leg(a.id, (a.lat, a.lon), b.id, (b.lat, b.lon), bucket)


def fare(km, travelers):
    """Cheapest car mix for the group; per-leg fare in VND."""
    cars = []
    left = travelers
    while left > 0:
        seats = 4 if left <= 4 else 6
        cars.append(seats)
        left -= seats
    total = 0
    for seats in cars:
        first, extra = config.FARES[seats]
        total += first + max(0., km - 2) * extra
    return round(total)
