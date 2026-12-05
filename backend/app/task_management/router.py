"""Projects, tasks, acceptance criteria and expected-vs-actual change comparison."""

import fnmatch
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.authentication.models import Role, User
from app.code_review.models import PullRequest
from app.common.db import get_db
from app.common.deps import get_current_user, membership_for, personal_org_id, require_org_role, user_org_ids
from app.common.pagination import Page, page_params, paginate
from app.repositories.models import Repository
from app.task_management.models import AcceptanceCriterion, Project, Task, TaskEvent, TaskKind, TaskPriority, TaskStatus

router = APIRouter(prefix="/api", tags=["tasks"])


# ---------- helpers ----------


def _project_for(db: Session, user: User, project_id: int, minimum: Role = Role.viewer) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    require_org_role(db, user, project.organization_id, minimum)
    return project


def _task_for(db: Session, user: User, task_id: int, minimum: Role = Role.viewer) -> Task:
    task = db.get(Task, task_id)
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    _project_for(db, user, task.project_id, minimum)
    return task


def _check_repo_in_org(db: Session, repo_id: int | None, org_id: int) -> None:
    if repo_id is None:
        return
    repo = db.get(Repository, repo_id)
    if repo is None or repo.organization_id != org_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Repository must belong to the project's organization")


# ---------- projects ----------


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=5000)
    repository_id: int | None = None
    organization_id: int | None = None


class ProjectPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=5000)
    repository_id: int | None = None


class ProjectOut(BaseModel):
    id: int
    organization_id: int
    name: str
    description: str | None
    repository_id: int | None
    created_at: datetime
    task_counts: dict[str, int] = {}


def _project_out(project: Project) -> ProjectOut:
    out = ProjectOut.model_validate(project, from_attributes=True)
    counts: dict[str, int] = {}
    for t in project.tasks:
        counts[t.status.value] = counts.get(t.status.value, 0) + 1
    out.task_counts = counts
    return out


@router.post("/projects", response_model=ProjectOut, status_code=201)
def create_project(body: ProjectIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> ProjectOut:
    org_id = body.organization_id or personal_org_id(db, user)
    require_org_role(db, user, org_id, Role.member)
    _check_repo_in_org(db, body.repository_id, org_id)
    project = Project(organization_id=org_id, name=body.name.strip(), description=body.description, repository_id=body.repository_id)
    db.add(project)
    db.commit()
    return _project_out(project)


@router.get("/projects", response_model=list[ProjectOut])
def list_projects(
    response: Response,
    page: Page = Depends(page_params(100, 500)),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ProjectOut]:
    stmt = select(Project).where(Project.organization_id.in_(user_org_ids(db, user))).order_by(Project.id.desc())
    return [_project_out(p) for p in paginate(db, stmt, page, response)]


@router.get("/projects/{project_id}", response_model=ProjectOut)
def get_project(project_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> ProjectOut:
    return _project_out(_project_for(db, user, project_id))


@router.patch("/projects/{project_id}", response_model=ProjectOut)
def update_project(
    project_id: int, body: ProjectPatch, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> ProjectOut:
    project = _project_for(db, user, project_id, Role.member)
    data = body.model_dump(exclude_unset=True)
    if "repository_id" in data:
        _check_repo_in_org(db, data["repository_id"], project.organization_id)
    for key, value in data.items():
        setattr(project, key, value)
    db.commit()
    return _project_out(project)


@router.delete("/projects/{project_id}", status_code=204)
def delete_project(project_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> Response:
    project = _project_for(db, user, project_id, Role.admin)
    db.delete(project)
    db.commit()
    return Response(status_code=204)


# ---------- tasks ----------


class CriterionOut(BaseModel):
    id: int
    position: int
    text: str
    is_met: bool
    evidence: str | None


class TaskEventOut(BaseModel):
    id: int
    actor_id: int | None
    created_at: datetime
    kind: str
    data: dict


class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    kind: TaskKind = TaskKind.task
    description: str | None = Field(default=None, max_length=20000)
    technical_requirements: str | None = Field(default=None, max_length=20000)
    status: TaskStatus = TaskStatus.todo
    priority: TaskPriority = TaskPriority.medium
    assignee_id: int | None = None
    repository_id: int | None = None
    branch: str | None = Field(default=None, max_length=200)
    pull_request_id: int | None = None
    expected_paths: list[str] = Field(default_factory=list, max_length=50)
    acceptance_criteria: list[str] = Field(default_factory=list, max_length=50)


class TaskPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    kind: TaskKind | None = None
    description: str | None = Field(default=None, max_length=20000)
    technical_requirements: str | None = Field(default=None, max_length=20000)
    status: TaskStatus | None = None
    priority: TaskPriority | None = None
    assignee_id: int | None = None
    repository_id: int | None = None
    branch: str | None = Field(default=None, max_length=200)
    pull_request_id: int | None = None
    expected_paths: list[str] | None = Field(default=None, max_length=50)


class TaskOut(BaseModel):
    id: int
    project_id: int
    kind: TaskKind
    title: str
    description: str | None
    technical_requirements: str | None
    status: TaskStatus
    priority: TaskPriority
    assignee_id: int | None
    repository_id: int | None
    branch: str | None
    pull_request_id: int | None
    expected_paths: list[str]
    created_at: datetime
    updated_at: datetime
    criteria: list[CriterionOut]


class TaskDetail(TaskOut):
    events: list[TaskEventOut]


def _validate_links(db: Session, project: Project, assignee_id: int | None, repository_id: int | None, pull_request_id: int | None) -> None:
    if assignee_id is not None:
        assignee = db.get(User, assignee_id)
        if assignee is None or membership_for(db, assignee, project.organization_id) is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Assignee must be a member of the organization")
    _check_repo_in_org(db, repository_id, project.organization_id)
    if pull_request_id is not None:
        pr = db.get(PullRequest, pull_request_id)
        if pr is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown pull request")
        _check_repo_in_org(db, pr.repository_id, project.organization_id)


@router.post("/projects/{project_id}/tasks", response_model=TaskDetail, status_code=201)
def create_task(project_id: int, body: TaskIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> Task:
    project = _project_for(db, user, project_id, Role.member)
    _validate_links(db, project, body.assignee_id, body.repository_id or project.repository_id, body.pull_request_id)
    task = Task(
        project_id=project.id,
        kind=body.kind,
        title=body.title.strip(),
        description=body.description,
        technical_requirements=body.technical_requirements,
        status=body.status,
        priority=body.priority,
        assignee_id=body.assignee_id,
        repository_id=body.repository_id or project.repository_id,
        branch=body.branch,
        pull_request_id=body.pull_request_id,
        expected_paths=[p.strip() for p in body.expected_paths if p.strip()],
    )
    task.criteria = [AcceptanceCriterion(position=i, text=t.strip()) for i, t in enumerate(body.acceptance_criteria) if t.strip()]
    task.events = [TaskEvent(actor_id=user.id, kind="created", data={"title": task.title})]
    db.add(task)
    db.commit()
    return task


@router.get("/projects/{project_id}/tasks", response_model=list[TaskOut])
def list_tasks(
    project_id: int,
    status_filter: TaskStatus | None = None,
    priority: TaskPriority | None = None,
    assignee_id: int | None = None,
    *,
    response: Response,
    page: Page = Depends(page_params(100, 500)),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[Task]:
    project = _project_for(db, user, project_id)
    stmt = select(Task).where(Task.project_id == project.id)
    if status_filter:
        stmt = stmt.where(Task.status == status_filter)
    if priority:
        stmt = stmt.where(Task.priority == priority)
    if assignee_id:
        stmt = stmt.where(Task.assignee_id == assignee_id)
    return paginate(db, stmt.order_by(Task.id.desc()), page, response)


@router.get("/tasks/{task_id}", response_model=TaskDetail)
def get_task(task_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> Task:
    return _task_for(db, user, task_id)


@router.patch("/tasks/{task_id}", response_model=TaskDetail)
def update_task(task_id: int, body: TaskPatch, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> Task:
    task = _task_for(db, user, task_id, Role.member)
    data = body.model_dump(exclude_unset=True)
    _validate_links(db, task.project, data.get("assignee_id"), data.get("repository_id"), data.get("pull_request_id"))
    for key, value in data.items():
        old = getattr(task, key)
        if old == value:
            continue
        setattr(task, key, value)
        serial = lambda v: v.value if hasattr(v, "value") else v  # noqa: E731
        task.events.append(TaskEvent(actor_id=user.id, kind=f"{key}_changed", data={"from": serial(old), "to": serial(value)}))
    db.commit()
    return task


@router.delete("/tasks/{task_id}", status_code=204)
def delete_task(task_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> Response:
    task = _task_for(db, user, task_id, Role.member)
    db.delete(task)
    db.commit()
    return Response(status_code=204)


class CriterionIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class CriterionPatch(BaseModel):
    text: str | None = Field(default=None, min_length=1, max_length=2000)
    is_met: bool | None = None
    evidence: str | None = Field(default=None, max_length=5000)


@router.post("/tasks/{task_id}/criteria", response_model=CriterionOut, status_code=201)
def add_criterion(
    task_id: int, body: CriterionIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> AcceptanceCriterion:
    task = _task_for(db, user, task_id, Role.member)
    criterion = AcceptanceCriterion(task_id=task.id, position=len(task.criteria), text=body.text.strip())
    db.add(criterion)
    task.events.append(TaskEvent(actor_id=user.id, kind="criterion_added", data={"text": criterion.text}))
    db.commit()
    return criterion


@router.patch("/criteria/{criterion_id}", response_model=CriterionOut)
def update_criterion(
    criterion_id: int, body: CriterionPatch, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> AcceptanceCriterion:
    criterion = db.get(AcceptanceCriterion, criterion_id)
    if criterion is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    task = _task_for(db, user, criterion.task_id, Role.member)
    data = body.model_dump(exclude_unset=True)
    if data.get("is_met") is True and not (data.get("evidence") or criterion.evidence):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Marking a criterion as met requires evidence (e.g. a test name, PR link or review)"
        )
    for key, value in data.items():
        setattr(criterion, key, value)
    if "is_met" in data:
        task.events.append(
            TaskEvent(
                actor_id=user.id,
                kind="criterion_met" if criterion.is_met else "criterion_unmet",
                data={"text": criterion.text, "evidence": criterion.evidence},
            )
        )
    db.commit()
    return criterion


@router.delete("/criteria/{criterion_id}", status_code=204)
def delete_criterion(criterion_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> Response:
    criterion = db.get(AcceptanceCriterion, criterion_id)
    if criterion is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    _task_for(db, user, criterion.task_id, Role.member)
    db.delete(criterion)
    db.commit()
    return Response(status_code=204)


def compare_changes(expected_patterns: list[str], changed_paths: list[str]) -> dict:
    """Expected-vs-actual: which expected patterns were touched, which weren't, what else changed."""
    matched: dict[str, list[str]] = {p: [] for p in expected_patterns}
    unexpected = []
    for path in changed_paths:
        hits = [p for p in expected_patterns if fnmatch.fnmatch(path, p) or path == p or path.startswith(p.rstrip("/") + "/")]
        for p in hits:
            matched[p].append(path)
        if not hits:
            unexpected.append(path)
    return {
        "expected_and_changed": {p: files for p, files in matched.items() if files},
        "expected_but_untouched": [p for p, files in matched.items() if not files],
        "changed_but_not_expected": unexpected,
    }


@router.get("/tasks/{task_id}/change-comparison")
def change_comparison(task_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    task = _task_for(db, user, task_id)
    if task.pull_request_id is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Link a pull request to this task first")
    pr = db.get(PullRequest, task.pull_request_id)
    if pr is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Linked pull request no longer exists")
    changed = [f.path for f in pr.files]
    result = compare_changes(task.expected_paths, changed)
    result.update(
        {
            "pull_request": {"id": pr.id, "number": pr.number, "title": pr.title},
            "changed_files": len(changed),
            "criteria_met": sum(c.is_met for c in task.criteria),
            "criteria_total": len(task.criteria),
            "note": None
            if task.expected_paths
            else "No expected paths were defined for this task, so every change is reported as unexpected.",
        }
    )
    return result
