"""Sessions: a user's workspaces, each with its own documents and chat.

This is what the README calls a notebook. Sources, chunks and messages keep
the session's ID in their `notebook_id` field.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, status
from pydantic import BaseModel

from src.api.deps import CurrentUser
from src.db.mongo import get_db

router = APIRouter(prefix="/sessions", tags=["sessions"])

MAX_LISTED = 100


class SessionOut(BaseModel):
    id: str
    title: str | None  # set from the first document
    updated_at: datetime


def _out(doc: dict[str, Any]) -> SessionOut:
    return SessionOut(id=doc["_id"], title=doc["title"], updated_at=doc["updated_at"])


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_session(user: CurrentUser) -> SessionOut:
    now = datetime.now(UTC)
    doc = {"_id": str(uuid.uuid4()), "user_id": str(user["_id"]), "title": None, "created_at": now, "updated_at": now}
    await get_db().sessions.insert_one(doc)
    return _out(doc)


@router.get("")
async def list_sessions(user: CurrentUser) -> list[SessionOut]:
    """The user's most recently used sessions first."""
    docs = await get_db().sessions.find({"user_id": str(user["_id"])}).sort("updated_at", -1).to_list(MAX_LISTED)
    return [_out(d) for d in docs]


async def touch_session(session: dict[str, Any], title: str | None = None) -> None:
    """Move the session to the top of the list, and name it if it has no title yet."""
    sessions = get_db().sessions
    await sessions.update_one({"_id": session["_id"]}, {"$set": {"updated_at": datetime.now(UTC)}})
    if title:
        await sessions.update_one({"_id": session["_id"], "title": None}, {"$set": {"title": title}})
