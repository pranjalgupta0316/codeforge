"""Deployment events reported by CI, used for the DORA change failure rate."""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.authentication.models import Role, User
from app.common.db import get_db, utcnow
from app.common.deps import get_current_user
from app.common.pagination import Page, page_params, paginate
from app.repositories.models import Deployment, DeploymentStatus
from app.repositories.router import get_repo_for_user
from app.repositories.tokens import UploadActor, upload_actor

router = APIRouter(prefix="/api", tags=["repositories"])


class DeploymentIn(BaseModel):
    status: DeploymentStatus
    environment: str = Field(default="production", min_length=1, max_length=60)
    commit_sha: str | None = Field(default=None, max_length=64, pattern=r"^[0-9a-fA-F]{7,64}$")
    ref: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=500)
    deployed_at: datetime | None = None

    @field_validator("deployed_at")
    @classmethod
    def not_in_future(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("must include a timezone, e.g. 2026-12-04T10:00:00Z")
        if value is not None and value > utcnow():
            raise ValueError("cannot be in the future")
        return value


class DeploymentOut(BaseModel):
    id: int
    environment: str
    status: DeploymentStatus
    commit_sha: str | None
    ref: str | None
    description: str | None
    deployed_at: datetime
    reported_with: str

    model_config = {"from_attributes": True}


class DeploymentPatch(BaseModel):
    status: DeploymentStatus


@router.post("/repositories/{repo_id}/deployments", response_model=DeploymentOut, status_code=201)
def report_deployment(body: DeploymentIn, actor: UploadActor = Depends(upload_actor), db: Session = Depends(get_db)) -> Deployment:
    """Record a deployment. Accepts a CI upload token or a signed-in member."""
    deployment = Deployment(
        repository_id=actor.repository.id,
        environment=body.environment.strip().lower(),
        status=body.status,
        commit_sha=body.commit_sha.lower() if body.commit_sha else None,
        ref=body.ref,
        description=body.description,
        deployed_at=body.deployed_at or utcnow(),
        reported_with=f"token {actor.token.name} ({actor.token.prefix}…)" if actor.token else "user session",
        reported_by_id=actor.user.id if actor.user else None,
    )
    db.add(deployment)
    db.commit()
    return deployment


@router.get("/repositories/{repo_id}/deployments", response_model=list[DeploymentOut])
def list_deployments(
    repo_id: int,
    response: Response,
    environment: str | None = None,
    page: Page = Depends(page_params()),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[Deployment]:
    repo = get_repo_for_user(db, user, repo_id)
    stmt = select(Deployment).where(Deployment.repository_id == repo.id)
    if environment:
        stmt = stmt.where(Deployment.environment == environment.lower())
    return paginate(db, stmt.order_by(Deployment.deployed_at.desc(), Deployment.id.desc()), page, response)


@router.patch("/deployments/{deployment_id}", response_model=DeploymentOut)
def mark_deployment(
    deployment_id: int, body: DeploymentPatch, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> Deployment:
    """Mark a deployment as failed (or not) after the fact, e.g. once an incident is traced to it."""
    deployment = db.get(Deployment, deployment_id)
    if deployment is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    get_repo_for_user(db, user, deployment.repository_id, Role.member)
    deployment.status = body.status
    db.commit()
    return deployment
