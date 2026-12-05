"""Request dependencies: current user, CSRF protection and organization authorization."""

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.authentication.models import ROLE_RANK, Membership, Organization, Role, User
from app.common.db import get_db
from app.common.security import CSRF_HEADER, SESSION_COOKIE, decode_access_token

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    token: str | None = None
    from_cookie = False
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
    elif SESSION_COOKIE in request.cookies:
        token = request.cookies[SESSION_COOKIE]
        from_cookie = True

    user_id = decode_access_token(token) if token else None
    if user_id is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")

    # Cookies are sent automatically by browsers, so state-changing cookie-authenticated
    # requests must carry a custom header that a cross-site form/page cannot add.
    if from_cookie and request.method not in SAFE_METHODS and request.headers.get(CSRF_HEADER) != "1":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing CSRF header")

    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    return user


def membership_for(db: Session, user: User, organization_id: int) -> Membership | None:
    return db.scalar(select(Membership).where(Membership.organization_id == organization_id, Membership.user_id == user.id))


def require_org_role(db: Session, user: User, organization_id: int, minimum: Role = Role.viewer) -> Membership:
    """Raise 404 for non-members (don't reveal the resource exists) and 403 for insufficient role."""
    membership = membership_for(db, user, organization_id)
    if membership is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    if ROLE_RANK[membership.role] < ROLE_RANK[minimum]:
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Requires {minimum.value} role")
    return membership


def personal_org_id(db: Session, user: User) -> int:
    org_id = db.scalar(select(Organization.id).join(Membership).where(Membership.user_id == user.id, Organization.is_personal.is_(True)))
    if org_id is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "User has no personal organization")
    return org_id


def user_org_ids(db: Session, user: User) -> list[int]:
    return list(db.scalars(select(Membership.organization_id).where(Membership.user_id == user.id)))


def client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None
