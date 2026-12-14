"""HTTP routes for job progress and saved conversations."""

import re

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from .accounts import bearer
from ..repositories.conversations import LIMIT

router = APIRouter(tags=["chat"])


class JobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=8000)
    parent_id: str | None = Field(default=None, max_length=100)
    clarification_id: str | None = Field(default=None, max_length=100)
    selected_place_id: str | None = Field(default=None, max_length=200)
    conversation_id: str | None = Field(default=None, min_length=1, max_length=100)
    location: dict | None = None


class SaveConversation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: str = Field(min_length=1, max_length=100)


def conversation_owner(request: Request):
    token = bearer(request)
    if token is None:
        raise HTTPException(401, "Đăng nhập để dùng Lịch sử chat.")
    return request.app.state.accounts.user_for_token(token)["id"]


def identity(request: Request):
    token = bearer(request)
    if token is not None:
        owner = request.app.state.accounts.user_for_token(token)["id"]
        return "user:" + str(owner)
    guest = request.headers.get("x-guest-token", "")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{32,100}", guest):
        raise HTTPException(401, "Thiếu mã phiên khách.")
    return "guest:" + guest


def public_job(job):
    return {k:v for k,v in job.items() if k != '_memory'}


def public_conversation(chat):
    return {**chat, 'turns':[public_job(turn) for turn in chat['turns']]}


@router.post("/jobs", status_code=202)
def submit_job(request: Request, body: JobRequest):
    owner = identity(request)
    try:
        return request.app.state.jobs.submit(
            owner, body.query, parent_id=body.parent_id, selected_place_id=body.selected_place_id,
            clarification_id=body.clarification_id, location=body.location, conversation_id=body.conversation_id,
        )
    except KeyError:
        raise HTTPException(404, "Không tìm thấy lượt hỏi trước.") from None
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except RuntimeError:
        raise HTTPException(503, "Hệ thống đang bận. Vui lòng thử lại sau.") from None


@router.get("/jobs/{job_id}")
def get_job(request: Request, job_id: str):
    owner = identity(request)
    try:
        return public_job(request.app.state.jobs.get(owner, job_id))
    except KeyError:
        raise HTTPException(404, "Không tìm thấy lượt hỏi.") from None


@router.get("/conversations")
def list_conversations(request: Request):
    return {"conversations": request.app.state.conversations.list(conversation_owner(request)), "limit": LIMIT}


@router.post("/conversations")
def save_conversation(request: Request, body: SaveConversation):
    owner = conversation_owner(request)
    try:
        return {"conversation": public_conversation(request.app.state.jobs.save_conversation("user:" + owner, body.job_id))}
    except KeyError:
        raise HTTPException(404, "Lượt chat này đã hết hạn lưu.") from None


@router.get("/conversations/{conversation_id}")
def get_conversation(request: Request, conversation_id: str):
    return {"conversation": public_conversation(request.app.state.conversations.read(conversation_owner(request), conversation_id))}


@router.delete("/conversations/{conversation_id}")
def delete_conversation(request: Request, conversation_id: str):
    request.app.state.conversations.delete(conversation_owner(request), conversation_id)
    return {"message": "Đã xóa cuộc chat."}
