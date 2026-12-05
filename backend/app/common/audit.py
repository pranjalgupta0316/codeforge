"""Audit logging and user notifications."""

import logging
from typing import Any

from sqlalchemy.orm import Session

from app.authentication.models import AuditEvent, Notification

logger = logging.getLogger("codeforge.audit")


def record_audit(
    db: Session,
    action: str,
    *,
    user_id: int | None = None,
    organization_id: int | None = None,
    target_type: str | None = None,
    target_id: Any = None,
    ip_address: str | None = None,
    details: dict | None = None,
) -> None:
    """Add an audit event to the current transaction (caller commits)."""
    db.add(
        AuditEvent(
            action=action,
            user_id=user_id,
            organization_id=organization_id,
            target_type=target_type,
            target_id=str(target_id) if target_id is not None else None,
            ip_address=ip_address,
            details=details or {},
        )
    )
    logger.info("audit action=%s user=%s target=%s:%s", action, user_id, target_type, target_id)


def notify(db: Session, user_id: int | None, kind: str, message: str, link: str | None = None) -> None:
    if user_id is None:
        return
    db.add(Notification(user_id=user_id, kind=kind, message=message[:500], link=link))
