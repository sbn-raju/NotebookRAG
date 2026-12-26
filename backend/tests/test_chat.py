"""Chat against real MongoDB and Qdrant. OpenAI is faked."""

import json

import openai
import pytest
from bson import ObjectId
from fastapi.testclient import TestClient

from src.core.config import get_settings
from src.db.mongo import get_db
from src.main import app
from src.services import rag
from src.workers.pipeline.chunk import Chunk
from src.workers.pipeline.index import delete_chunks, index_chunks
from tests.accounts import accounts


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def chat(client, monkeypatch):
    """Two people with one document each, and a fake model that cites passage 1."""
    prompts, embedded, sources, requests = [], [], [], []
    state = {"error": False}

    class Stream:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def __aiter__(self):
            for text in ("It is ", "blue [1]."):
                delta = type("D", (), {"content": text})
                yield type("E", (), {"choices": [type("C", (), {"delta": delta})]})
                if state["error"]:
                    raise openai.OpenAIError("connection lost")

    class Completions:
        async def create(self, **kwargs):
            prompts.append(kwargs["messages"])
            requests.append(kwargs)
            return Stream()

    async def embed(text):
        embedded.append(text)
        return [0.1] * get_settings().qdrant_vector_size

    fake = type("Client", (), {"chat": type("Chat", (), {"completions": Completions()})})
    monkeypatch.setattr(rag, "get_openai", lambda: fake)
    monkeypatch.setattr(rag, "embed_query", embed)

    async def add_source(user_id, session_id, text, status="ready", model=None):
        source = {"_id": ObjectId(), "user_id": user_id, "notebook_id": session_id,
                  "filename": "facts.pdf", "status": status,
                  "embedding_model": model or get_settings().openai_embedding_model}
        await get_db().sources.insert_one(source)
        await index_chunks(source, [Chunk(0, 3, text, 5)], [[0.1] * get_settings().qdrant_vector_size])
        sources.append(source)

    with accounts(client) as people:
        a, b = people.create(), people.create()
        sa, sb = people.new_session(a), people.new_session(b)
        client.portal.call(add_source, a.id, sa, "The sky is blue.")
        client.portal.call(add_source, b.id, sb, "SECRET of person B.")
        yield {"a": a, "b": b, "sa": sa, "sb": sb, "prompts": prompts, "embedded": embedded, "state": state,
               "people": people, "add_source": add_source, "requests": requests}

        async def remove():
            for s in sources:
                await delete_chunks(s)

        client.portal.call(remove)


def _ask(client, account, session, question):
    r = client.post(f"/api/v1/sessions/{session}/messages", headers=account.headers, json={"content": question})
    assert r.status_code == 200, r.text
    return [json.loads(line[6:]) for line in r.text.split("\n\n") if line]


def test_answer_is_streamed_cited_and_saved(client, chat):
    events = _ask(client, chat["a"], chat["sa"], "What colour is the sky?")
    assert [e["type"] for e in events] == ["delta", "delta", "done"]
    message = events[-1]["message"]
    assert message["content"] == "It is blue [1]."
    [citation] = message["citations"]
    assert (citation["number"], citation["filename"], citation["page"], citation["text"]) == \
        (1, "facts.pdf", 3, "The sky is blue.")

    saved = client.get(f"/api/v1/sessions/{chat['sa']}/messages", headers=chat["a"].headers).json()
    assert [m["role"] for m in saved] == ["user", "assistant"] and saved[1] == message


@pytest.mark.parametrize(("model", "effort"), [("gpt-4o-mini", openai.omit), ("gpt-6-luna", "low")])
def test_reasoning_effort_is_only_sent_to_reasoning_models(client, chat, monkeypatch, model, effort):
    monkeypatch.setattr(get_settings(), "openai_chat_model", model)
    _ask(client, chat["a"], chat["sa"], "What colour is the sky?")
    assert (chat["requests"][-1]["model"], chat["requests"][-1]["reasoning_effort"]) == (model, effort)


def test_only_own_ready_documents_reach_the_model(client, chat):
    client.portal.call(chat["add_source"], chat["a"].id, chat["sa"], "UNFINISHED text", "processing")
    client.portal.call(chat["add_source"], chat["a"].id, chat["sa"], "OUTDATED text", "ready", "older-model")
    _ask(client, chat["a"], chat["sa"], "Tell me everything")
    prompt = json.dumps(chat["prompts"][-1])
    assert "The sky is blue." in prompt
    assert "SECRET" not in prompt and "UNFINISHED" not in prompt and "OUTDATED" not in prompt


def test_follow_up_uses_the_conversation(client, chat):
    _ask(client, chat["a"], chat["sa"], "What colour is the sky?")
    _ask(client, chat["a"], chat["sa"], "And at night?")
    assert chat["embedded"][-1] == "What colour is the sky?\nAnd at night?"
    assert [m["role"] for m in chat["prompts"][-1]] == ["system", "user", "assistant", "user"]


def test_interrupted_answer_is_reported_and_not_saved(client, chat):
    chat["state"]["error"] = True
    events = _ask(client, chat["a"], chat["sa"], "What colour is the sky?")
    assert [e["type"] for e in events] == ["delta", "error"] and "connection" not in events[-1]["message"]
    assert client.get(f"/api/v1/sessions/{chat['sa']}/messages", headers=chat["a"].headers).json() == []


def test_other_peoples_sessions_do_not_exist(client, chat):
    a, sb = chat["a"], chat["sb"]
    base = f"/api/v1/sessions/{sb}"
    assert client.get(f"{base}/messages", headers=a.headers).status_code == 404
    assert client.post(f"{base}/messages", headers=a.headers, json={"content": "hi"}).status_code == 404
    assert client.get(f"{base}/sources", headers=a.headers).status_code == 404
    assert client.get(f"{base}/sources").status_code == 401
    assert [s["id"] for s in client.get("/api/v1/sessions", headers=a.headers).json()] == [chat["sa"]]


def test_needs_a_ready_document(client, chat):
    empty = chat["people"].new_session(chat["a"])
    r = client.post(f"/api/v1/sessions/{empty}/messages", headers=chat["a"].headers, json={"content": "hi"})
    assert r.status_code == 409
