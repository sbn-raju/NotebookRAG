import json
import logging
import re
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

import openai
from fastapi import APIRouter, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, StringConstraints

from src.api.deps import CurrentUser, OwnedSession, rate_limit
from src.api.sessions import touch_session
from src.core.config import get_settings
from src.db.mongo import get_db
from src.services.messaging import PermanentJobError
from src.services.rag import HISTORY_MESSAGES, Passage, retrieve, stream_answer

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/sessions/{session_id}/messages", tags=["chat"])


class Question(BaseModel):
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class Citation(BaseModel):
    number: int
    chunk_id: str
    source_id: str
    filename: str
    page: int | None
    text: str


class MessageOut(BaseModel):
    id: str
    role: Literal["user", "assistant"]
    content: str
    citations: list[Citation]


def _out(doc: dict[str, Any]) -> MessageOut:
    return MessageOut(id=doc["_id"], **{k: doc[k] for k in ("role", "content", "citations")})


@router.get("")
async def list_messages(session: OwnedSession) -> list[MessageOut]:
    docs = await get_db().messages.find({"notebook_id": session["_id"]}).sort("created_at", 1).to_list()
    return [_out(d) for d in docs]


@router.post("")
async def ask(body: Question, session: OwnedSession, user: CurrentUser) -> StreamingResponse:
    """Answer from the session's documents, as server-sent events:

    {"type": "delta", "text"} repeatedly, then {"type": "done", "message"} or {"type": "error", "message"}.
    The question and answer are saved together once the answer is complete.
    """
    user_id = str(user["_id"])
    await rate_limit("chat", user_id, limit=20, window_s=60)
    db = get_db()
    asked_at = datetime.now(UTC)
    # Vectors of different models can't be compared: after a model change, a
    # document is left out until src/scripts/reindex.py has re-indexed it.
    ready = await db.sources.find({"notebook_id": session["_id"], "user_id": user_id, "status": "ready",
                                   "embedding_model": get_settings().openai_embedding_model},
                                  {"filename": 1}).to_list()
    if not ready:
        raise HTTPException(status.HTTP_409_CONFLICT, "Add a document and wait until it is ready")
    history = await db.messages.find({"notebook_id": session["_id"]}) \
        .sort("created_at", -1).limit(HISTORY_MESSAGES).to_list()
    history.reverse()
    try:
        passages = await retrieve(user_id, session["_id"], {str(s["_id"]): s["filename"] for s in ready},
                                  body.content, history)
    except (PermanentJobError, RuntimeError) as e:  # raised by embed_query
        logger.exception("Could not embed a question")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Answers are not available right now") from e

    async def events() -> AsyncIterator[str]:
        answer = ""
        try:
            async for text in stream_answer(body.content, passages, history):
                answer += text
                yield _event({"type": "delta", "text": text})
            if not answer.strip():
                raise RuntimeError("the model returned no text")
            message = await _save(session, user_id, body.content, asked_at, answer, passages)
        except (openai.OpenAIError, RuntimeError):
            logger.exception("Could not answer a question")
            yield _event({"type": "error", "message": "The answer could not be completed. Try again."})
            return
        yield _event({"type": "done", "message": _out(message).model_dump()})

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def _event(data: dict[str, Any]) -> str:
    return f"data: {json.dumps(data)}\n\n"


async def _save(session: dict[str, Any], user_id: str, question: str, asked_at: datetime,
                answer: str, passages: list[Passage]) -> dict[str, Any]:
    cited = {int(n) for n in re.findall(r"\[(\d+)\]", answer)}
    base = {"notebook_id": session["_id"], "user_id": user_id}
    message = {**base, "_id": str(uuid.uuid4()), "role": "assistant", "content": answer.strip(),
               "citations": [p.as_dict() for p in passages if p.number in cited],
               "created_at": datetime.now(UTC)}
    await get_db().messages.insert_many([
        {**base, "_id": str(uuid.uuid4()), "role": "user", "content": question, "citations": [],
         "created_at": asked_at},
        message,
    ])
    await touch_session(session)
    return message
