"""Sign-in and profile. Needs the compose services."""

import pytest
from bson import ObjectId
from fastapi.testclient import TestClient

from src.db.mongo import get_db
from src.main import app
from tests.accounts import PASSWORD, accounts

API = "/api/v1"


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def people(client):
    with accounts(client) as a:
        yield a


def _login(client, email, password=PASSWORD):
    return client.post(f"{API}/auth/login", json={"email": email, "password": password})


def test_signup_never_exposes_or_stores_the_password(client, people):
    a = people.create()
    me = client.get(f"{API}/auth/me", headers=a.headers).json()
    assert me == {"id": a.id, "email": a.email, "name": "Test Person"}

    async def stored():
        return await get_db().users.find_one({"_id": ObjectId(a.id)})

    assert client.portal.call(stored)["password_hash"].startswith("$argon2id$")


def test_signup_rejects_duplicates_and_bad_input(client, people):
    a = people.create()
    body = {"name": "B", "email": a.email.upper(), "password": PASSWORD}
    assert client.post(f"{API}/auth/signup", json=body).status_code == 409  # emails ignore case
    assert client.post(f"{API}/auth/signup", json={**body, "email": "nope"}).status_code == 422
    assert client.post(f"{API}/auth/signup", json={**body, "password": "short"}).status_code == 422


def test_login_gives_the_same_answer_for_unknown_email_and_wrong_password(client, people):
    a = people.create()
    assert _login(client, a.email.upper()).status_code == 200
    wrong, unknown = _login(client, a.email, "wrong password"), _login(client, "nobody@example.com")
    assert wrong.status_code == unknown.status_code == 401 and wrong.json() == unknown.json()


def test_login_attempts_are_limited(client, people):
    a = people.create()
    codes = [_login(client, a.email, "wrong password").status_code for _ in range(11)]
    assert codes == [401] * 10 + [429]


def test_refresh_cookie_is_protected_and_single_use(client, people):
    a = people.create()
    cookie = _login(client, a.email).headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Path=/api/v1/auth" in cookie
    old = client.cookies["refresh_token"]
    r = client.post(f"{API}/auth/refresh")
    assert r.status_code == 200 and r.json()["user"]["id"] == a.id
    assert client.cookies["refresh_token"] != old

    client.cookies.clear()
    assert client.post(f"{API}/auth/refresh", headers={"Cookie": f"refresh_token={old}"}).status_code == 401


def test_logout_revokes_the_refresh_token(client, people):
    people.create()
    cookie = {"Cookie": f"refresh_token={client.cookies['refresh_token']}"}
    assert client.post(f"{API}/auth/logout").status_code == 204
    assert "refresh_token" not in client.cookies
    assert client.post(f"{API}/auth/refresh", headers=cookie).status_code == 401


def test_refresh_and_access_tokens_are_not_interchangeable(client, people):
    a = people.create()
    refresh = client.cookies["refresh_token"]
    assert client.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {refresh}"}).status_code == 401
    client.cookies.clear()
    assert client.post(f"{API}/auth/refresh", headers={"Cookie": f"refresh_token={a.token}"}).status_code == 401


def test_password_change_signs_out_other_devices(client, people):
    a = people.create()
    url, new = f"{API}/auth/password", "a brand new one"
    r = client.post(url, headers=a.headers, json={"current_password": "wrong", "new_password": new})
    assert r.status_code == 400
    r = client.post(url, headers=a.headers, json={"current_password": PASSWORD, "new_password": new})
    assert r.status_code == 200
    assert client.get(f"{API}/auth/me", headers=a.headers).status_code == 401  # the old token
    fresh = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert client.get(f"{API}/auth/me", headers=fresh).status_code == 200
    assert _login(client, a.email).status_code == 401 and _login(client, a.email, new).status_code == 200


def test_rename(client, people):
    a = people.create()
    assert client.patch(f"{API}/auth/me", headers=a.headers, json={"name": "  "}).status_code == 422
    assert client.patch(f"{API}/auth/me", headers=a.headers, json={"name": " New "}).json()["name"] == "New"
