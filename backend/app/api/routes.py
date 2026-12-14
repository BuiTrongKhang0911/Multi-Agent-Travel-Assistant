"""Bounded POI-only lookups for route comparison and optional road geometry."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from ..services.route_data import GeometryRateLimited, GeometryUnavailable, day_context, road_geometry

router = APIRouter(prefix='/routes', tags=['routes'])


class RouteIds(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=50)

    @field_validator('ids')
    @classmethod
    def bounded_ids(cls, ids):
        if any(not 0 < len(identity) <= 150 for identity in ids):
            raise ValueError('Mã địa điểm không hợp lệ.')
        return ids


class DayContext(RouteIds):
    weekday: Literal['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']


@router.post('/context')
def route_context(payload: DayContext):
    try:
        return day_context(tuple(dict.fromkeys(payload.ids)), payload.weekday)
    except KeyError:
        raise HTTPException(422, 'Có điểm ghé nằm ngoài danh mục hiện tại.')


@router.post('/geometry')
def route_geometry(payload: RouteIds):
    if len(payload.ids) < 2:
        raise HTTPException(422, 'Cần ít nhất hai điểm.')
    try:
        return road_geometry(tuple(payload.ids))
    except KeyError:
        raise HTTPException(422, 'Địa điểm nằm ngoài danh mục.')
    except GeometryRateLimited as error:
        raise HTTPException(429, str(error), headers={'Retry-After': '1'}) from error
    except GeometryUnavailable as error:
        raise HTTPException(503, str(error)) from error
