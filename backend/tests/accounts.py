"""Real accounts for API tests, created through the API and removed afterwards."""

import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field

from fastapi.testclient import TestClient

from src.db.mongo import get_db
from src.services.redis_client import get_redis

PASSWORD = "correct horse"


@dataclass
class Account:
    id: str
    email: str
    token: str

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


@dataclass
class Accounts:
    client: TestClient
    emails: list[str] = field(default_factory=list)

    def create(self, name: str = "Test Person") -> Account:
        email = f"{uuid.uuid4().hex}@example.com"
        self.emails.append(email)
        r = self.client.post("/api/v1/auth/signup", json={"name": name, "email": email, "password": PASSWORD})
        assert r.status_code == 201, r.text
        return Account(r.json()["user"]["id"], email, r.json()["access_token"])

    def new_session(self, account: Account) -> str:
        return self.client.post("/api/v1/sessions", headers=account.headers).json()["id"]


async def _clear_limits():
    # Only the per-address limits: every test shares one address.
    await get_redis().delete("ratelimit:signup:testclient", "ratelimit:login-ip:testclient")


@contextmanager
def accounts(client: TestClient):
    client.portal.call(_clear_limits)
    made = Accounts(client)
    yield made

    async def remove():
        db = get_db()
        ids = [str(u["_id"]) async for u in db.users.find({"email": {"$in": made.emails}})]
        for collection in (db.sessions, db.sources, db.messages, db.chunks):
            await collection.delete_many({"user_id": {"$in": ids}})
        await db.users.delete_many({"email": {"$in": made.emails}})
        for user_id in ids:
            async for key in get_redis().scan_iter(f"*:{user_id}*"):
                await get_redis().delete(key)

    client.portal.call(remove)
    client.portal.call(_clear_limits)
    client.cookies.clear()
