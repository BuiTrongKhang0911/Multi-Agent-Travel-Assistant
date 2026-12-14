"""Resolve administrative names and test the stored POI point against their polygons."""
from __future__ import annotations

from functools import lru_cache

from travel_agent.shared.administrative_boundaries.registry import registry, valid_point


LEVELS = ('district', 'ward')


@lru_cache(maxsize=512)
def resolve(level, name):
    hits = registry().resolve(name, level)
    return hits[0] if len(hits) == 1 else None


def suggestions(level, name):
    return registry().suggestions(name, level)


@lru_cache(maxsize=16384)
def _covers(level, name, point):
    feature = resolve(level, name)
    return registry().covers(feature, point) if feature is not None else None


def membership(area, poi):
    """True/False by polygon, or None if a boundary or a valid point is unavailable."""
    point = valid_point(poi.raw)
    return _covers(area['level'], area['name'], point) if point is not None else None
