"""Authentication (email/password + GitHub OAuth), profile and organizations."""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.authentication.models import ROLE_RANK, AuditEvent, GitHubAccount, Membership, Notification, Organization, Role, User
from app.authentication.service import create_user, insert_org_with_unique_slug, link_github
from app.common.audit import record_audit
from app.common.config import get_settings
from app.common.db import get_db, utcnow
from app.common.deps import client_ip, get_current_user, require_org_role
from app.common.rate_limit import auth_rate_limit
from app.common.security import (
    SESSION_COOKIE,
    create_access_token,
    hash_password,
    random_state,
    verify_password,
)
from app.integrations import github

router = APIRouter(prefix="/api/auth", tags=["authentication"])
org_router = APIRouter(prefix="/api", tags=["organizations"])
OAUTH_STATE_COOKIE = "codeforge_oauth_state"


class RegisterIn(BaseModel):
    email: EmailStr
    display_name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=10, max_length=200)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)


class OrgOut(BaseModel):
    id: int
    name: str
    slug: str
    is_personal: bool
    role: Role


class UserOut(BaseModel):
    id: int
    email: str
    display_name: str
    avatar_url: str | None
    github_login: str | None
    has_password: bool
    organizations: list[OrgOut]
    github_oauth_enabled: bool


def _user_out(db: Session, user: User) -> UserOut:
    rows = db.execute(
        select(Organization, Membership.role).join(Membership).where(Membership.user_id == user.id).order_by(Organization.id)
    ).all()
    gh = db.scalar(select(GitHubAccount).where(GitHubAccount.user_id == user.id))
    settings = get_settings()
    return UserOut(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        avatar_url=user.avatar_url,
        github_login=gh.login if gh else None,
        has_password=user.password_hash is not None,
        organizations=[OrgOut(id=o.id, name=o.name, slug=o.slug, is_personal=o.is_personal, role=r) for o, r in rows],
        github_oauth_enabled=bool(settings.github_client_id and settings.github_client_secret),
    )


def _set_session(response: Response, user_id: int) -> None:
    settings = get_settings()
    response.set_cookie(
        SESSION_COOKIE,
        create_access_token(user_id),
        max_age=settings.access_token_ttl_minutes * 60,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


@router.post("/register", response_model=UserOut, status_code=201, dependencies=[Depends(auth_rate_limit)])
def register(body: RegisterIn, request: Request, response: Response, db: Session = Depends(get_db)) -> UserOut:
    if db.scalar(select(User.id).where(func.lower(User.email) == body.email.lower())) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists")
    user = create_user(db, body.email, body.display_name.strip(), hash_password(body.password))
    record_audit(db, "user.register", user_id=user.id, target_type="user", target_id=user.id, ip_address=client_ip(request))
    db.commit()
    _set_session(response, user.id)
    return _user_out(db, user)


@router.post("/login", response_model=UserOut, dependencies=[Depends(auth_rate_limit)])
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)) -> UserOut:
    user = db.scalar(select(User).where(func.lower(User.email) == body.email.lower()))
    if user is None or not verify_password(body.password, user.password_hash if user else None) or not user.is_active:
        record_audit(db, "user.login_failed", ip_address=client_ip(request), details={"email": body.email.lower()})
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")
    record_audit(db, "user.login", user_id=user.id, ip_address=client_ip(request))
    db.commit()
    _set_session(response, user.id)
    return _user_out(db, user)


@router.post("/logout", status_code=204)
def logout(response: Response) -> Response:
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.status_code = 204
    return response


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> UserOut:
    return _user_out(db, user)


class ProfileIn(BaseModel):
    display_name: str = Field(min_length=1, max_length=120)


@router.patch("/me", response_model=UserOut)
def update_profile(body: ProfileIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> UserOut:
    user.display_name = body.display_name.strip()
    db.commit()
    return _user_out(db, user)


class PasswordIn(BaseModel):
    current_password: str | None = None
    new_password: str = Field(min_length=10, max_length=200)


@router.post("/me/password", status_code=204, dependencies=[Depends(auth_rate_limit)])
def change_password(body: PasswordIn, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> Response:
    if user.password_hash and not verify_password(body.current_password or "", user.password_hash):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Current password is incorrect")
    user.password_hash = hash_password(body.new_password)
    record_audit(db, "user.password_changed", user_id=user.id, ip_address=client_ip(request))
    db.commit()
    return Response(status_code=204)


# ---------- GitHub OAuth ----------


def _callback_url() -> str:
    return f"{get_settings().backend_public_url.rstrip('/')}/api/auth/github/callback"


@router.get("/github/login")
def github_login() -> RedirectResponse:
    settings = get_settings()
    if not (settings.github_client_id and settings.github_client_secret):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "GitHub OAuth is not configured on this server")
    state = random_state()
    resp = RedirectResponse(github.oauth_authorize_url(state, _callback_url()), status_code=302)
    resp.set_cookie(OAUTH_STATE_COOKIE, state, max_age=600, httponly=True, secure=settings.cookie_secure, samesite="lax")
    return resp


@router.get("/github/callback")
def github_callback(request: Request, code: str = "", state: str = "", db: Session = Depends(get_db)) -> RedirectResponse:
    settings = get_settings()
    front = settings.frontend_url.rstrip("/")
    expected = request.cookies.get(OAUTH_STATE_COOKIE)
    if not code or not state or not expected or state != expected:
        return RedirectResponse(f"{front}/login?error=oauth_state", status_code=302)
    try:
        token, scopes = github.exchange_code(code, _callback_url())
        gh_user = github.get_authenticated_user(token)
    except github.GitHubError:
        return RedirectResponse(f"{front}/login?error=oauth_failed", status_code=302)

    # If already logged in, link GitHub to the current account; otherwise log in / sign up.
    current: User | None = None
    try:
        current = get_current_user(request, db)
    except HTTPException:
        current = None
    account = db.scalar(select(GitHubAccount).where(GitHubAccount.github_user_id == gh_user["id"]))
    if current is not None:
        if account is not None and account.user_id != current.id:
            return RedirectResponse(f"{front}/settings?error=github_linked_elsewhere", status_code=302)
        user = current
    elif account is not None:
        user = account.user
    else:
        email = (gh_user.get("email") or f"{gh_user['id']}+{gh_user['login']}@users.noreply.github.com").lower()
        existing = db.scalar(select(User).where(func.lower(User.email) == email))
        if existing is not None:
            # Never silently merge into a password account: require login + explicit linking.
            return RedirectResponse(f"{front}/login?error=email_exists_link_from_settings", status_code=302)
        user = create_user(db, email, gh_user.get("name") or gh_user["login"], None)
    link_github(db, user, gh_user, token, scopes)
    record_audit(db, "user.github_linked", user_id=user.id, ip_address=client_ip(request), details={"login": gh_user["login"]})
    db.commit()
    resp = RedirectResponse(f"{front}/app", status_code=302)
    resp.delete_cookie(OAUTH_STATE_COOKIE)
    _set_session(resp, user.id)
    return resp


@router.delete("/github", status_code=204)
def github_disconnect(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> Response:
    if user.password_hash is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Set a password before disconnecting GitHub, or you'd be locked out")
    account = db.scalar(select(GitHubAccount).where(GitHubAccount.user_id == user.id))
    if account:
        db.delete(account)
        record_audit(db, "user.github_unlinked", user_id=user.id, ip_address=client_ip(request))
        db.commit()
    return Response(status_code=204)


# ---------- Notifications ----------


class NotificationOut(BaseModel):
    id: int
    created_at: datetime
    kind: str
    message: str
    link: str | None
    read_at: datetime | None


@router.get("/notifications", response_model=list[NotificationOut])
def notifications(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[Notification]:
    return list(db.scalars(select(Notification).where(Notification.user_id == user.id).order_by(Notification.id.desc()).limit(50)))


@router.post("/notifications/read", status_code=204)
def mark_notifications_read(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> Response:
    for n in db.scalars(select(Notification).where(Notification.user_id == user.id, Notification.read_at.is_(None))):
        n.read_at = utcnow()
    db.commit()
    return Response(status_code=204)


# ---------- Organizations ----------


class OrgCreateIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)


class MemberOut(BaseModel):
    user_id: int
    email: str
    display_name: str
    role: Role


class MemberIn(BaseModel):
    email: EmailStr
    role: Role = Role.member


@org_router.post("/organizations", response_model=OrgOut, status_code=201)
def create_org(body: OrgCreateIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> OrgOut:
    org = insert_org_with_unique_slug(db, body.name.strip(), body.name, is_personal=False)
    db.add(Membership(organization_id=org.id, user_id=user.id, role=Role.owner))
    record_audit(db, "org.create", user_id=user.id, organization_id=org.id)
    db.commit()
    return OrgOut(id=org.id, name=org.name, slug=org.slug, is_personal=False, role=Role.owner)


@org_router.get("/organizations/{org_id}/members", response_model=list[MemberOut])
def list_members(org_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[MemberOut]:
    require_org_role(db, user, org_id, Role.viewer)
    rows = db.execute(select(User, Membership.role).join(Membership).where(Membership.organization_id == org_id)).all()
    return [MemberOut(user_id=u.id, email=u.email, display_name=u.display_name, role=r) for u, r in rows]


@org_router.post("/organizations/{org_id}/members", response_model=MemberOut, status_code=201)
def add_member(org_id: int, body: MemberIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> MemberOut:
    require_org_role(db, user, org_id, Role.admin)
    org = db.get(Organization, org_id)
    if org is None or org.is_personal:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Personal workspaces cannot have members")
    if body.role == Role.owner:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Ownership cannot be granted this way")
    target = db.scalar(select(User).where(func.lower(User.email) == body.email.lower()))
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No CodeForge user with that email")
    membership = db.scalar(select(Membership).where(Membership.organization_id == org_id, Membership.user_id == target.id))
    if membership is None:
        membership = Membership(organization_id=org_id, user_id=target.id, role=body.role)
        db.add(membership)
    elif membership.role != Role.owner:
        membership.role = body.role
    record_audit(
        db,
        "org.member_set",
        user_id=user.id,
        organization_id=org_id,
        target_type="user",
        target_id=target.id,
        details={"role": body.role.value},
    )
    db.commit()
    return MemberOut(user_id=target.id, email=target.email, display_name=target.display_name, role=membership.role)


class MemberRoleIn(BaseModel):
    role: Role


def _owner_count(db: Session, org_id: int) -> int:
    return (
        db.scalar(select(func.count()).select_from(Membership).where(Membership.organization_id == org_id, Membership.role == Role.owner))
        or 0
    )


def _target_membership(db: Session, org_id: int, user_id: int) -> Membership:
    target = db.scalar(select(Membership).where(Membership.organization_id == org_id, Membership.user_id == user_id))
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found")
    return target


@org_router.patch("/organizations/{org_id}/members/{member_id}", response_model=MemberOut)
def change_member_role(
    org_id: int, member_id: int, body: MemberRoleIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> MemberOut:
    """Admins manage viewer/member/admin roles; only owners grant or remove ownership. The last owner cannot be demoted."""
    actor = require_org_role(db, user, org_id, Role.admin)
    target = _target_membership(db, org_id, member_id)
    touches_owner = Role.owner in (target.role, body.role)
    if touches_owner and actor.role != Role.owner:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only owners can grant or remove ownership")
    if target.role == Role.owner and body.role != Role.owner and _owner_count(db, org_id) <= 1:
        raise HTTPException(status.HTTP_409_CONFLICT, "An organization needs at least one owner")
    previous = target.role
    target.role = body.role
    record_audit(
        db,
        "org.member_role",
        user_id=user.id,
        organization_id=org_id,
        target_type="user",
        target_id=member_id,
        details={"from": previous.value, "to": body.role.value},
    )
    db.commit()
    member = db.get(User, member_id)
    if member is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found")
    return MemberOut(user_id=member.id, email=member.email, display_name=member.display_name, role=target.role)


@org_router.delete("/organizations/{org_id}/members/{member_id}", status_code=204)
def remove_member(org_id: int, member_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> Response:
    """Members may leave; admins remove non-owners; owners remove anyone. The last owner cannot leave or be removed."""
    org = db.get(Organization, org_id)
    actor = require_org_role(db, user, org_id, Role.viewer)
    if org is None or org.is_personal:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Personal workspaces have no other members")
    target = _target_membership(db, org_id, member_id)
    leaving = member_id == user.id
    if not leaving:
        if ROLE_RANK[actor.role] < ROLE_RANK[Role.admin]:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Requires admin role")
        if target.role == Role.owner and actor.role != Role.owner:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Only owners can remove an owner")
    if target.role == Role.owner and _owner_count(db, org_id) <= 1:
        raise HTTPException(status.HTTP_409_CONFLICT, "An organization needs at least one owner")
    db.delete(target)
    record_audit(db, "org.member_removed", user_id=user.id, organization_id=org_id, target_type="user", target_id=member_id)
    db.commit()
    return Response(status_code=204)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


@router.get("/me/export")
def export_my_data(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> JSONResponse:
    """Everything CodeForge stores that is about or authored by the signed-in user, as a JSON download."""
    from app.code_review.models import ReviewComment, ReviewFinding
    from app.task_management.models import TaskEvent

    memberships = db.execute(select(Organization, Membership.role).join(Membership).where(Membership.user_id == user.id)).all()
    data = {
        "exported_at": utcnow().isoformat(),
        "profile": {
            "id": user.id,
            "email": user.email,
            "display_name": user.display_name,
            "created_at": _iso(user.created_at),
            "github_login": user.github_account.login if user.github_account else None,
        },
        "organizations": [{"id": o.id, "name": o.name, "personal": o.is_personal, "role": r.value} for o, r in memberships],
        "review_comments": [
            {"review_id": c.review_id, "file": c.file_path, "line": c.line, "body": c.body, "created_at": _iso(c.created_at)}
            for c in db.scalars(select(ReviewComment).where(ReviewComment.author_id == user.id))
        ],
        "finding_decisions": [
            {"finding_id": f.id, "rule": f.rule_id, "status": f.status.value, "note": f.decision_note}
            for f in db.scalars(select(ReviewFinding).where(ReviewFinding.decided_by_id == user.id))
        ],
        "task_events": [
            {"task_id": e.task_id, "kind": e.kind, "data": e.data, "created_at": _iso(e.created_at)}
            for e in db.scalars(select(TaskEvent).where(TaskEvent.actor_id == user.id))
        ],
        "notifications": [
            {"message": n.message, "link": n.link, "created_at": _iso(n.created_at)}
            for n in db.scalars(select(Notification).where(Notification.user_id == user.id))
        ],
        "audit_events": [
            {"action": a.action, "ip_address": a.ip_address, "details": a.details, "created_at": _iso(a.created_at)}
            for a in db.scalars(select(AuditEvent).where(AuditEvent.user_id == user.id).order_by(AuditEvent.created_at))
        ],
    }
    return JSONResponse(data, headers={"Content-Disposition": 'attachment; filename="codeforge-export.json"'})


class DeleteAccountIn(BaseModel):
    password: str | None = Field(default=None, max_length=200)
    confirm: str = Field(max_length=20)


@router.delete("/me", status_code=204)
def delete_my_account(
    body: DeleteAccountIn, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> Response:
    """Delete the account, its personal workspace and any organization it alone belongs to.

    Shared organizations where this user is the only owner block deletion until ownership is transferred.
    Work in shared organizations stays, with the author shown as a deleted user.
    """
    if body.confirm != "DELETE":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Type DELETE to confirm")
    if user.password_hash and not verify_password(body.password or "", user.password_hash):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Password is incorrect")

    to_delete: list[int] = []
    blocking: list[str] = []
    for org, role in db.execute(select(Organization, Membership.role).join(Membership).where(Membership.user_id == user.id)).all():
        others = db.scalar(
            select(func.count()).select_from(Membership).where(Membership.organization_id == org.id, Membership.user_id != user.id)
        )
        if org.is_personal or not others:
            to_delete.append(org.id)
        elif role == Role.owner and _owner_count(db, org.id) <= 1:
            blocking.append(org.name)
    if blocking:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Make someone else an owner first: {', '.join(sorted(blocking))}")

    record_audit(db, "user.deleted", ip_address=client_ip(request), details={"user_id": user.id})
    user_id = user.id
    db.expunge_all()
    # Rely on database-level ON DELETE CASCADE / SET NULL rather than loading every row into the session.
    if to_delete:
        db.execute(delete(Organization).where(Organization.id.in_(to_delete)))
    db.execute(delete(User).where(User.id == user_id))
    db.commit()
    resp = Response(status_code=204)
    resp.delete_cookie(SESSION_COOKIE, path="/")
    return resp
