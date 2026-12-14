"""Project POIs and the Planning travel model for interactive comparisons."""
from __future__ import annotations

import os
import threading
import time
from functools import lru_cache

import httpx

from travel_agent.planning import config
from travel_agent.planning.kb import travel
from travel_agent.planning.kb.travel import PUBLIC_URL
from travel_agent.planning.kb.store import Poi, Store
from travel_agent.poi_identity import canonical_poi_id
from travel_agent.shared.labels.repository import mongo_label_repository
from travel_agent.shared.labels.workers import label_workers

from ..repositories.pois import poi_repository


def get_live_store(*, ids=None, role=None):
    repository = poi_repository()
    rows = repository.by_ids(ids or ())
    if role:
        rows.extend(row for page in repository.pages(role=role) for row in page)
    return Store(rows, label_repository=mongo_label_repository(), label_worker_factory=label_workers)


def places_for(ids):
    pois = {row['poi']['_id']: Poi(row['poi']) for row in poi_repository().by_ids(ids)}
    return [pois[canonical_poi_id(identity)] for identity in ids]


@lru_cache(maxsize=128)
def day_context(ids: tuple[str, ...], weekday: str):
    places = places_for(ids)
    snapshot = travel._load()
    indices = snapshot['index']
    estimated = False
    matrix = []
    for origin in places:
        row = []
        for destination in places:
            minutes, km = travel.between(origin, destination)
            a, b = indices.get(origin.id), indices.get(destination.id)
            if origin.id != destination.id and (origin.id, destination.id) not in travel._RUNTIME:
                estimated |= (a is None or b is None or snapshot['duration_s'][a][b] is None
                              or snapshot['distance_m'][a][b] is None)
            row.append((minutes, km))
        matrix.append(row)
    return {
        'places': [{
            '_id': p.id, 'name': p.name, 'latitude': p.lat, 'longitude': p.lon,
            'address': p.raw.get('address'), 'hours': p.intervals(weekday),
            'hoursKnown': (p.raw.get('opening_hours') or {}).get('status') == 'source_listed',
        } for p in places],
        'matrix': matrix, 'estimated': estimated,
        'accessMinutes': config.ACCESS_MINUTES, 'meals': config.MEALS,
    }


class GeometryRateLimited(Exception):
    pass


class GeometryUnavailable(Exception):
    pass


# The shared public OSRM endpoint accepts one request per second; cache each ordered route.
_geometry_lock = threading.Lock()
_last_request = 0.0


@lru_cache(maxsize=256)
def road_geometry(ids: tuple[str, ...]):
    global _last_request
    places = places_for(ids)
    coords = ';'.join(f'{p.lon:.6f},{p.lat:.6f}' for p in places)
    base = os.getenv('TRAVEL_OSRM_URL', PUBLIC_URL).rstrip('/')
    with _geometry_lock:
        if time.monotonic() - _last_request < 1:
            raise GeometryRateLimited('Thử lại sau một giây.')
        _last_request = time.monotonic()
    try:
        response = httpx.get(f'{base}/route/v1/driving/{coords}', timeout=6,
                             params={'overview': 'simplified', 'geometries': 'geojson'},
                             headers={'User-Agent': 'TravelAssistant-Mobile/1.0'})
        response.raise_for_status()
        body = response.json()
        geometry = body['routes'][0]['geometry']
        if geometry['type'] != 'LineString' or not geometry['coordinates']:
            raise ValueError('Missing line')
        return {'coordinates': geometry['coordinates']}
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
        raise GeometryUnavailable('Chưa tải được đường đi theo đường phố.') from None
