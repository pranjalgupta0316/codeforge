"""User/account operations shared by routers and jobs."""

import re
import secrets

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.authentication.models import GitHubAccount, Membership, Organization, Role, User
from app.common.security import decrypt_secret, encrypt_secret


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:100] or "org"


def unique_org_slug(db: Session, base: str) -> str:
    slug = _slugify(base)
    candidate = slug
    while db.scalar(select(Organization.id).where(Organization.slug == candidate)) is not None:
        candidate = f"{slug}-{secrets.token_hex(3)}"
    return candidate


def insert_org_with_unique_slug(db: Session, name: str, slug_base: str, is_personal: bool) -> Organization:
    """Insert an organization, retrying with a random suffix if a concurrent request took the slug first."""
    slug = unique_org_slug(db, slug_base)
    for _ in range(5):
        org = Organization(name=name, slug=slug, is_personal=is_personal)
        try:
            with db.begin_nested():
                db.add(org)
                db.flush()
            return org
        except IntegrityError:
            slug = f"{_slugify(slug_base)}-{secrets.token_hex(3)}"
    raise RuntimeError("Could not allocate a unique organization slug")


def create_user(db: Session, email: str, display_name: str, password_hash: str | None) -> User:
    """Create a user together with their personal organization (owner role)."""
    user = User(email=email.lower(), display_name=display_name, password_hash=password_hash)
    db.add(user)
    db.flush()
    org = insert_org_with_unique_slug(db, f"{display_name}'s workspace", display_name, is_personal=True)
    db.add(Membership(organization_id=org.id, user_id=user.id, role=Role.owner))
    db.flush()
    return user


def link_github(db: Session, user: User, gh_user: dict, token: str, scopes: str) -> GitHubAccount:
    account = db.scalar(select(GitHubAccount).where(GitHubAccount.github_user_id == gh_user["id"]))
    if account is None:
        account = GitHubAccount(user_id=user.id, github_user_id=gh_user["id"], login=gh_user["login"], encrypted_token="")
        db.add(account)
    account.user_id = user.id
    account.login = gh_user["login"]
    account.encrypted_token = encrypt_secret(token)
    account.scopes = scopes
    if gh_user.get("avatar_url") and not user.avatar_url:
        user.avatar_url = gh_user["avatar_url"]
    db.flush()
    return account


def github_token_for_user(db: Session, user_id: int | None) -> str | None:
    if user_id is None:
        return None
    account = db.scalar(select(GitHubAccount).where(GitHubAccount.user_id == user_id))
    if account is None:
        return None
    return decrypt_secret(account.encrypted_token)
