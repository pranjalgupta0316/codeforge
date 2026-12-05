"""Repository-scoped CI upload tokens: creation, listing, revocation and request authentication."""

import hashlib
import secrets
from dataclasses import dataclass

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.authentication.models import Role, User
from app.common.audit import record_audit
from app.common.db import get_db, utcnow
from app.common.deps import client_ip, get_current_user
from app.repositories.models import Repository, RepositoryToken
from app.repositories.router import get_repo_for_user

TOKEN_PREFIX = "cf_"  # noqa: S105 - a public prefix, not a secret
MAX_ACTIVE_TOKENS = 20
router = APIRouter(prefix="/api", tags=["repositories"])


def hash_token(token: str) -> str:
    # Tokens carry 256 bits of randomness, so a fast hash is sufficient (no dictionary attack is possible).
    return hashlib.sha256(token.encode()).hexdigest()


class TokenIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class TokenOut(BaseModel):
    id: int
    name: str
    prefix: str
    created_at: str
    last_used_at: str | None
    revoked: bool


class TokenCreated(TokenOut):
    token: str


def _out(t: RepositoryToken) -> TokenOut:
    return TokenOut(
        id=t.id,
        name=t.name,
        prefix=t.prefix,
        created_at=t.created_at.isoformat(),
        last_used_at=t.last_used_at.isoformat() if t.last_used_at else None,
        revoked=t.revoked_at is not None,
    )


@router.get("/repositories/{repo_id}/tokens", response_model=list[TokenOut])
def list_tokens(repo_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[TokenOut]:
    get_repo_for_user(db, user, repo_id, Role.admin)
    rows = db.scalars(select(RepositoryToken).where(RepositoryToken.repository_id == repo_id).order_by(RepositoryToken.created_at.desc()))
    return [_out(t) for t in rows]


@router.post("/repositories/{repo_id}/tokens", response_model=TokenCreated, status_code=201)
def create_token(
    repo_id: int, body: TokenIn, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> TokenCreated:
    repo = get_repo_for_user(db, user, repo_id, Role.admin)
    active = db.scalars(
        select(RepositoryToken.id).where(RepositoryToken.repository_id == repo_id, RepositoryToken.revoked_at.is_(None))
    ).all()
    if len(active) >= MAX_ACTIVE_TOKENS:
        raise HTTPException(status.HTTP_409_CONFLICT, f"A repository can have at most {MAX_ACTIVE_TOKENS} active tokens")
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    row = RepositoryToken(
        repository_id=repo.id, name=body.name.strip(), token_hash=hash_token(token), prefix=token[:10], created_by_id=user.id
    )
    db.add(row)
    db.flush()
    record_audit(
        db,
        "repository.token_created",
        user_id=user.id,
        organization_id=repo.organization_id,
        target_type="repository_token",
        target_id=row.id,
        ip_address=client_ip(request),
    )
    db.commit()
    return TokenCreated(**_out(row).model_dump(), token=token)


@router.delete("/repositories/{repo_id}/tokens/{token_id}", status_code=204)
def revoke_token(repo_id: int, token_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> Response:
    repo = get_repo_for_user(db, user, repo_id, Role.admin)
    row = db.get(RepositoryToken, token_id)
    if row is None or row.repository_id != repo.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    if row.revoked_at is None:
        row.revoked_at = utcnow()
        record_audit(
            db,
            "repository.token_revoked",
            user_id=user.id,
            organization_id=repo.organization_id,
            target_type="repository_token",
            target_id=row.id,
        )
        db.commit()
    return Response(status_code=204)


@dataclass
class UploadActor:
    repository: Repository
    user: User | None
    token: RepositoryToken | None


def upload_actor(repo_id: int, request: Request, db: Session = Depends(get_db)) -> UploadActor:
    """Authenticate a test-result upload by a repository token (CI) or a signed-in member."""
    header = request.headers.get("Authorization", "")
    bearer = header[7:].strip() if header.lower().startswith("bearer ") else ""
    if bearer.startswith(TOKEN_PREFIX):
        row = db.scalar(select(RepositoryToken).where(RepositoryToken.token_hash == hash_token(bearer)))
        # Same response for unknown, revoked and other-repository tokens: nothing to learn by probing.
        if row is None or row.revoked_at is not None or row.repository_id != repo_id:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or revoked token")
        row.last_used_at = utcnow()
        repo = db.get(Repository, repo_id)
        if repo is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or revoked token")
        return UploadActor(repository=repo, user=None, token=row)
    user = get_current_user(request, db)
    return UploadActor(repository=get_repo_for_user(db, user, repo_id, Role.member), user=user, token=None)
