from urllib.parse import parse_qs, urlparse

from app.common import rate_limit
from app.common.config import get_settings
from tests.conftest import CSRF, register


def test_register_login_me_logout(client):
    user = register(client, "alice")
    assert user["email"] == "alice@example.com"
    assert user["organizations"][0]["role"] == "owner"
    assert client.get("/api/auth/me").json()["display_name"] == "alice"

    client.post("/api/auth/logout", headers=CSRF)
    assert client.get("/api/auth/me").status_code == 401

    bad = client.post("/api/auth/login", json={"email": "alice@example.com", "password": "wrong-password"}, headers=CSRF)
    assert bad.status_code == 401
    good = client.post("/api/auth/login", json={"email": "ALICE@example.com", "password": "correct-horse-battery"}, headers=CSRF)
    assert good.status_code == 200
    assert client.get("/api/auth/me").status_code == 200


def test_duplicate_email_and_validation(client):
    register(client, "bob")
    dup = client.post(
        "/api/auth/register", json={"email": "bob@example.com", "display_name": "b", "password": "correct-horse-battery"}, headers=CSRF
    )
    assert dup.status_code == 409
    short = client.post("/api/auth/register", json={"email": "x@example.com", "display_name": "x", "password": "short"}, headers=CSRF)
    assert short.status_code == 422
    bad_email = client.post(
        "/api/auth/register", json={"email": "not-an-email", "display_name": "x", "password": "correct-horse-battery"}, headers=CSRF
    )
    assert bad_email.status_code == 422


def test_session_cookie_is_httponly(client):
    resp = client.post(
        "/api/auth/register", json={"email": "c@example.com", "display_name": "c", "password": "correct-horse-battery"}, headers=CSRF
    )
    cookie = resp.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie


def test_csrf_header_required_for_cookie_mutations(client):
    register(client)
    resp = client.post("/api/projects", json={"name": "p"})  # no CSRF header
    assert resp.status_code == 403
    assert client.post("/api/projects", json={"name": "p"}, headers=CSRF).status_code == 201


def test_unauthenticated_and_bad_token(client):
    assert client.get("/api/repositories").status_code == 401
    assert client.get("/api/repositories", headers={"Authorization": "Bearer garbage"}).status_code == 401


def test_rate_limit_on_login(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "auth_rate_limit_per_minute", 3)
    rate_limit.reset()
    codes = [client.post("/api/auth/login", json={"email": "n@example.com", "password": "x"}, headers=CSRF).status_code for _ in range(5)]
    assert codes[:3] == [401, 401, 401]
    assert codes[3:] == [429, 429]


def test_change_password(client):
    register(client, "dave")
    wrong = client.post("/api/auth/me/password", json={"current_password": "nope", "new_password": "another-long-password"}, headers=CSRF)
    assert wrong.status_code == 400
    ok = client.post(
        "/api/auth/me/password", json={"current_password": "correct-horse-battery", "new_password": "another-long-password"}, headers=CSRF
    )
    assert ok.status_code == 204
    client.post("/api/auth/logout", headers=CSRF)
    assert (
        client.post("/api/auth/login", json={"email": "dave@example.com", "password": "another-long-password"}, headers=CSRF).status_code
        == 200
    )


def test_github_oauth_flow_creates_user_and_encrypts_token(client, fake_github):
    start = client.get("/api/auth/github/login", follow_redirects=False)
    assert start.status_code == 302
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]

    forged = client.get("/api/auth/github/callback?code=abc&state=forged", follow_redirects=False)
    assert "error=oauth_state" in forged.headers["location"]

    done = client.get(f"/api/auth/github/callback?code=abc&state={state}", follow_redirects=False)
    assert done.status_code == 302 and done.headers["location"].endswith("/app")
    me = client.get("/api/auth/me").json()
    assert me["github_login"] == "octo" and me["has_password"] is False

    from sqlalchemy import select

    from app.authentication.models import GitHubAccount
    from app.common.db import SessionLocal

    with SessionLocal() as db:
        account = db.scalar(select(GitHubAccount))
        assert account is not None and "gho_fake" not in account.encrypted_token

    # Cannot disconnect GitHub without a password (would lock the user out)
    assert client.delete("/api/auth/github", headers=CSRF).status_code == 400


def test_security_headers_and_health(client):
    resp = client.get("/api/health")
    assert resp.status_code == 200 and resp.json()["checks"]["database"] == "ok"
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["X-Frame-Options"] == "DENY"
    assert "X-Request-ID" in resp.headers


def test_org_slug_collision_is_retried(client):
    """A slug taken between the uniqueness check and the insert must not fail registration."""
    from unittest.mock import patch

    from app.authentication import service

    register(client, "samename")
    with patch.object(service, "unique_org_slug", return_value="samename"):
        resp = client.post(
            "/api/auth/register",
            json={"email": "second@example.com", "display_name": "samename", "password": "a-long-password-1"},
            headers=CSRF,
        )
    assert resp.status_code == 201, resp.text
    slugs = [o["slug"] for o in resp.json()["organizations"]]
    assert slugs[0].startswith("samename-")
