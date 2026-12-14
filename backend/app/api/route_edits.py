"""HTTP endpoints for itinerary replacements."""

from fastapi import APIRouter, HTTPException

from ..services import route_edits

router = APIRouter(prefix="/routes/replacements", tags=["routes"])


@router.post("/options")
def options(request: route_edits.Search):
    try:
        return route_edits.options(request)
    except (route_edits.CannotReplace, route_edits.InvalidRouteEdit) as error:
        raise HTTPException(422, str(error)) from error


@router.post("/preview")
def preview(request: route_edits.Preview):
    try:
        return route_edits.preview(request)
    except route_edits.InvalidRouteEdit as error:
        raise HTTPException(422, str(error)) from error
