"""Thin GitHub REST API client.

All network access to GitHub goes through this module so it can be mocked in tests
(``set_transport``) and so limits/timeouts are enforced in one place.
"""

import base64
from typing import Any
from urllib.parse import urlencode

import httpx

from app.common.config import get_settings

TIMEOUT = httpx.Timeout(20.0, connect=10.0)
_transport: httpx.BaseTransport | None = None


class GitHubError(Exception):
    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


def set_transport(transport: httpx.BaseTransport | None) -> None:
    """Test hook: route all GitHub traffic through ``transport``."""
    global _transport
    _transport = transport


def _client(token: str | None = None, base_url: str | None = None) -> httpx.Client:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "CodeForge",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx.Client(
        base_url=base_url or get_settings().github_api_url,
        headers=headers,
        timeout=TIMEOUT,
        transport=_transport,
        follow_redirects=True,
    )


def _check(resp: httpx.Response) -> Any:
    if resp.status_code == 404:
        raise GitHubError("Not found on GitHub (or no access)", 404)
    if resp.status_code in (401, 403):
        remaining = resp.headers.get("x-ratelimit-remaining")
        if remaining == "0":
            raise GitHubError("GitHub API rate limit exceeded; connect GitHub to raise the limit", 429)
        raise GitHubError("GitHub denied access", resp.status_code)
    if resp.status_code >= 400:
        raise GitHubError(f"GitHub API error {resp.status_code}", resp.status_code)
    return resp.json()


# ---------- OAuth ----------


def oauth_authorize_url(state: str, redirect_uri: str) -> str:
    settings = get_settings()
    query = urlencode(
        {
            "client_id": settings.github_client_id,
            "redirect_uri": redirect_uri,
            "scope": "read:user user:email repo",
            "state": state,
            "allow_signup": "true",
        }
    )
    return f"{settings.github_oauth_url}/login/oauth/authorize?{query}"


def exchange_code(code: str, redirect_uri: str) -> tuple[str, str]:
    settings = get_settings()
    with _client(base_url=settings.github_oauth_url) as client:
        resp = client.post(
            "/login/oauth/access_token",
            data={
                "client_id": settings.github_client_id,
                "client_secret": settings.github_client_secret,
                "code": code,
                "redirect_uri": redirect_uri,
            },
            headers={"Accept": "application/json"},
        )
    data = _check(resp)
    if "access_token" not in data:
        raise GitHubError(f"OAuth exchange failed: {data.get('error', 'unknown error')}", 400)
    return data["access_token"], data.get("scope", "")


def get_authenticated_user(token: str) -> dict:
    with _client(token) as client:
        user = _check(client.get("/user"))
        if not user.get("email"):
            try:
                emails = _check(client.get("/user/emails"))
                primary = next((e for e in emails if e.get("primary") and e.get("verified")), None)
                if primary:
                    user["email"] = primary["email"]
            except GitHubError:
                pass
    return user


# ---------- Repositories ----------


def list_user_repos(token: str, page: int = 1, per_page: int = 50) -> list[dict]:
    with _client(token) as client:
        return _check(
            client.get(
                "/user/repos",
                params={"sort": "pushed", "per_page": per_page, "page": page, "affiliation": "owner,collaborator,organization_member"},
            )
        )


def get_repo(full_name: str, token: str | None) -> dict:
    with _client(token) as client:
        return _check(client.get(f"/repos/{full_name}"))


def resolve_ref(full_name: str, ref: str, token: str | None) -> str:
    """Resolve a branch/tag/sha to a full commit SHA."""
    with _client(token) as client:
        data = _check(client.get(f"/repos/{full_name}/commits/{ref}"))
    return data["sha"]


def download_tarball(full_name: str, sha: str, token: str | None, max_bytes: int) -> bytes:
    with _client(token) as client, client.stream("GET", f"/repos/{full_name}/tarball/{sha}") as resp:
        if resp.status_code >= 400:
            resp.read()
            _check(resp)
        chunks: list[bytes] = []
        total = 0
        for chunk in resp.iter_bytes():
            total += len(chunk)
            if total > max_bytes:
                raise GitHubError(f"Repository archive exceeds {max_bytes // (1024 * 1024)} MB limit", 413)
            chunks.append(chunk)
    return b"".join(chunks)


def get_file_text(full_name: str, path: str, ref: str, token: str | None, max_bytes: int = 1_000_000) -> str | None:
    """Return file text at ``ref`` or None if missing/binary/too large."""
    with _client(token) as client:
        resp = client.get(f"/repos/{full_name}/contents/{path}", params={"ref": ref})
    if resp.status_code == 404:
        return None
    data = _check(resp)
    if not isinstance(data, dict) or data.get("type") != "file" or data.get("size", 0) > max_bytes:
        return None
    if data.get("encoding") != "base64":
        return None
    try:
        return base64.b64decode(data["content"]).decode("utf-8")
    except (UnicodeDecodeError, ValueError):
        return None


# ---------- Pull requests ----------


def list_pulls(full_name: str, token: str | None, state: str = "open", per_page: int = 30) -> list[dict]:
    with _client(token) as client:
        return _check(client.get(f"/repos/{full_name}/pulls", params={"state": state, "per_page": per_page}))


def get_pull(full_name: str, number: int, token: str | None) -> dict:
    with _client(token) as client:
        return _check(client.get(f"/repos/{full_name}/pulls/{number}"))


def list_pull_files(full_name: str, number: int, token: str | None, max_files: int = 300) -> list[dict]:
    files: list[dict] = []
    page = 1
    with _client(token) as client:
        while len(files) < max_files:
            batch = _check(client.get(f"/repos/{full_name}/pulls/{number}/files", params={"per_page": 100, "page": page}))
            files.extend(batch)
            if len(batch) < 100:
                break
            page += 1
    return files[:max_files]
