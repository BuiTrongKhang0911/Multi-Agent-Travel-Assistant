"""Account and saved-trip HTTP routes."""

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import JSONResponse

from ..services.accounts import account_request

router = APIRouter(tags=["accounts", "trips"])


def bearer(request: Request):
    header = request.headers.get("authorization")
    if header is None:
        return None
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(401, "Phiên đăng nhập không hợp lệ.")
    return token


def _dispatch(request: Request, path: str, body: dict | None):
    result = account_request(request.app.state.accounts, request.method, path, body or {}, bearer(request))
    if result is None:
        raise HTTPException(404, "Không tìm thấy tài nguyên.")
    status, value = result
    return JSONResponse(status_code=status, content=value)


@router.post("/auth/register", status_code=201)
@router.post("/auth/login")
@router.post("/auth/forgot")
@router.post("/auth/reset")
@router.post("/auth/logout")
@router.get("/me")
@router.get("/trips")
@router.post("/trips", status_code=201)
def account_endpoint(request: Request, body: dict | None = Body(None)):
    return _dispatch(request, request.scope["route"].path, body)


@router.get("/trips/{trip_id}")
@router.patch("/trips/{trip_id}")
@router.delete("/trips/{trip_id}")
def trip_endpoint(request: Request, trip_id: str, body: dict | None = Body(None)):
    return _dispatch(request, f"/trips/{trip_id}", body)
