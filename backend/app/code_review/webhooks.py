"""GitHub webhooks: re-import and re-review a pull request when it is opened or updated.

Each repository has its own signing secret, derived as HMAC(server secret key, repo id + nonce).
Only the nonce is stored, so a database leak alone does not reveal the secret, and rotating the
nonce invalidates the old secret immediately.
"""

import hashlib
import hmac
import json
import logging
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.authentication.models import Role, User
from app.authentication.service import github_token_for_user
from app.code_review.models import ReviewSession
from app.code_review.service import import_pull_request
from app.common.audit import record_audit
from app.common.config import get_settings
from app.common.db import get_db, utcnow
from app.common.deps import client_ip, get_current_user
from app.common.jobs import dispatch
from app.integrations import github
from app.repositories.models import Repository
from app.repositories.router import get_repo_for_user

logger = logging.getLogger("codeforge.webhooks")
router = APIRouter(prefix="/api", tags=["code review"])

MAX_PAYLOAD_BYTES = 5 * 1024 * 1024
REVIEW_ACTIONS = {"opened", "synchronize", "reopened", "ready_for_review"}


def webhook_secret(repo: Repository) -> str | None:
    if not repo.webhook_nonce:
        return None
    key = get_settings().secret_key.encode()
    return hmac.new(key, f"codeforge-webhook:{repo.id}:{repo.webhook_nonce}".encode(), hashlib.sha256).hexdigest()


def _signature_ok(secret: str, body: bytes, header: str | None) -> bool:
    if not header or not header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header)


class WebhookOut(BaseModel):
    enabled: bool
    payload_url: str
    secret: str | None = None  # only returned when created or rotated
    last_delivery_at: str | None
    last_event: str | None


def _payload_url(request: Request, repo_id: int) -> str:
    base = get_settings().backend_public_url.rstrip("/") or str(request.base_url).rstrip("/")
    return f"{base}/api/webhooks/github/{repo_id}"


def _out(request: Request, repo: Repository, secret: str | None = None) -> WebhookOut:
    return WebhookOut(
        enabled=repo.webhook_nonce is not None,
        payload_url=_payload_url(request, repo.id),
        secret=secret,
        last_delivery_at=repo.webhook_last_delivery_at.isoformat() if repo.webhook_last_delivery_at else None,
        last_event=repo.webhook_last_event,
    )


@router.get("/repositories/{repo_id}/webhook", response_model=WebhookOut)
def get_webhook(repo_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> WebhookOut:
    return _out(request, get_repo_for_user(db, user, repo_id, Role.admin))


@router.post("/repositories/{repo_id}/webhook", response_model=WebhookOut)
def enable_webhook(repo_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> WebhookOut:
    """Turn webhooks on, or rotate the secret if already on. The secret is returned only here."""
    repo = get_repo_for_user(db, user, repo_id, Role.admin)
    rotated = repo.webhook_nonce is not None
    repo.webhook_nonce = secrets.token_hex(16)
    record_audit(
        db,
        "repository.webhook_rotated" if rotated else "repository.webhook_enabled",
        user_id=user.id,
        organization_id=repo.organization_id,
        target_type="repository",
        target_id=repo.id,
        ip_address=client_ip(request),
    )
    db.commit()
    return _out(request, repo, webhook_secret(repo))


@router.delete("/repositories/{repo_id}/webhook", status_code=204)
def disable_webhook(repo_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> Response:
    repo = get_repo_for_user(db, user, repo_id, Role.admin)
    if repo.webhook_nonce is not None:
        repo.webhook_nonce = None
        record_audit(
            db,
            "repository.webhook_disabled",
            user_id=user.id,
            organization_id=repo.organization_id,
            target_type="repository",
            target_id=repo.id,
            ip_address=client_ip(request),
        )
        db.commit()
    return Response(status_code=204)


async def _raw_body(request: Request) -> bytes:
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_PAYLOAD_BYTES:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Payload too large")
    return body


@router.post("/webhooks/github/{repo_id}", status_code=202)
def receive_github_webhook(repo_id: int, request: Request, body: bytes = Depends(_raw_body), db: Session = Depends(get_db)) -> dict:
    """Signed GitHub deliveries. Unknown repositories and bad signatures get the same 401.

    Sync on purpose: importing the PR makes blocking GitHub API calls, which run in the threadpool.
    """
    repo = db.get(Repository, repo_id)
    secret = webhook_secret(repo) if repo is not None else None
    if repo is None or secret is None or not _signature_ok(secret, body, request.headers.get("X-Hub-Signature-256")):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid signature")
    event = request.headers.get("X-GitHub-Event", "")
    try:
        payload = json.loads(body or b"{}")
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Body is not JSON") from exc

    action = payload.get("action") if isinstance(payload, dict) else None
    repo.webhook_last_delivery_at = utcnow()
    repo.webhook_last_event = f"{event}.{action}" if action else event
    db.commit()

    if event == "ping":
        return {"status": "ok"}
    if event != "pull_request" or action not in REVIEW_ACTIONS:
        return {"status": "ignored", "reason": f"event {repo.webhook_last_event} does not trigger a review"}
    full_name = ((payload.get("repository") or {}).get("full_name") or "").lower()
    if full_name != repo.full_name.lower():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Payload is for a different repository")
    number = (payload.get("pull_request") or {}).get("number")
    if not isinstance(number, int) or number <= 0:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Missing pull request number")

    # Re-read the PR from the GitHub API instead of trusting the payload's content.
    try:
        pr = import_pull_request(db, repo, number, github_token_for_user(db, repo.connected_by_id))
    except github.GitHubError as exc:
        db.rollback()
        logger.warning("webhook import failed repo=%s pr=%s: %s", repo.id, number, exc)
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Could not read the pull request from GitHub") from exc
    already = db.scalar(select(ReviewSession.id).where(ReviewSession.pull_request_id == pr.id, ReviewSession.head_sha == pr.head_sha))
    review = None
    if already is None:
        review = ReviewSession(pull_request_id=pr.id, head_sha=pr.head_sha, created_by_id=None)
        db.add(review)
        record_audit(db, "pull_request.webhook_review", organization_id=repo.organization_id, target_type="pull_request", target_id=pr.id)
    db.commit()
    if review is None:
        return {"status": "unchanged", "pull_request_id": pr.id, "reason": "this commit was already reviewed"}
    dispatch("run_review", review.id)
    return {"status": "review_queued", "pull_request_id": pr.id, "review_id": review.id}
