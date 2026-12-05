"""Debugging investigations: observed failures -> suspected causes -> confirmed cause."""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.authentication.models import Role, User
from app.code_review.diff import added_lines
from app.code_review.models import PullRequest
from app.common.audit import record_audit
from app.common.db import get_db, utcnow
from app.common.deps import get_current_user
from app.common.pagination import Page, page_params, paginate
from app.debugging.analysis import FailureInput, debugging_steps, group_failures, suspect_causes
from app.debugging.models import Investigation, InvestigationStatus
from app.repositories.models import JobStatus, RepositorySnapshot, SourceFile
from app.repositories.router import get_repo_for_user
from app.testing_engine.models import CaseStatus, RegressionReport, TestCaseResult, TestRun

router = APIRouter(prefix="/api", tags=["debugging"])


def _investigation_for(db: Session, user: User, inv_id: int, minimum: Role = Role.viewer) -> Investigation:
    inv = db.get(Investigation, inv_id)
    if inv is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    get_repo_for_user(db, user, inv.repository_id, minimum)
    return inv


def _test_file_for(case: TestCaseResult, known: set[str]) -> str | None:
    if case.file:
        return case.file.replace("\\", "/")
    if case.classname:
        parts = case.classname.split(".")
        for end in range(len(parts), 0, -1):
            for ext in (".py", ".ts", ".js", ".tsx", ".java", ".kt"):
                candidate = "/".join(parts[:end]) + ext
                if candidate in known:
                    return candidate
                # JUnit class names omit the source root (src/test/java/...)
                if ext in (".java", ".kt"):
                    matches = [k for k in known if k.endswith("/" + candidate)]
                    if len(matches) == 1:
                        return matches[0]
    return None


class CreateIn(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    test_run_id: int | None = None
    regression_report_id: int | None = None

    @model_validator(mode="after")
    def one_source(self) -> "CreateIn":
        if (self.test_run_id is None) == (self.regression_report_id is None):
            raise ValueError("Provide exactly one of test_run_id or regression_report_id")
        return self


class InvestigationOut(BaseModel):
    id: int
    repository_id: int
    test_run_id: int | None
    regression_report_id: int | None
    title: str
    status: InvestigationStatus
    failure_groups: list
    suspected_causes: list
    debugging_steps: list
    confirmed_cause: str | None
    confirmation_evidence: str | None
    confirmed_by_id: int | None
    confirmed_at: datetime | None
    notes: list
    created_at: datetime


@router.post("/investigations", response_model=InvestigationOut, status_code=201)
def create_investigation(body: CreateIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> Investigation:
    report: RegressionReport | None = None
    if body.regression_report_id is not None:
        report = db.get(RegressionReport, body.regression_report_id)
        if report is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Regression report not found")
        run = db.get(TestRun, report.head_run_id)
    else:
        run = db.get(TestRun, body.test_run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Test run not found")
    repo = get_repo_for_user(db, user, run.repository_id, Role.member)

    failing = [c for c in run.cases if c.status in (CaseStatus.failed, CaseStatus.error)]
    if report is not None:  # only newly introduced failures are relevant to a regression
        new_ids = {e["test_id"] for e in report.newly_failing}
        failing = [c for c in failing if c.test_id in new_ids]
    if not failing:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "There are no failing tests to investigate")

    snapshot = db.scalar(
        select(RepositorySnapshot)
        .where(RepositorySnapshot.repository_id == repo.id, RepositorySnapshot.status == JobStatus.succeeded)
        .order_by(RepositorySnapshot.id.desc())
        .limit(1)
    )
    file_rows = (
        db.execute(select(SourceFile.path, SourceFile.internal_deps, SourceFile.is_test).where(SourceFile.snapshot_id == snapshot.id)).all()
        if snapshot
        else []
    )
    known = {p for p, _, _ in file_rows}
    test_imports = {p: deps or [] for p, deps, is_test in file_rows if is_test}

    pr_id = (report.pull_request_id if report else None) or run.pull_request_id
    pr = db.get(PullRequest, pr_id) if pr_id else None
    changed: dict[str, dict] = {}
    if pr is not None:
        for f in pr.files:
            changed[f.path] = {"additions": f.additions, "deletions": f.deletions, "changed_lines": {n for n, _ in added_lines(f.patch)}}
            known.add(f.path)

    groups = group_failures([FailureInput(c.test_id, c.file, c.message, c.details) for c in failing], known)
    test_files = {c.test_id: _test_file_for(c, known) for c in failing}
    suspects = suspect_causes(groups, changed, test_imports, test_files)
    notes_auto = []
    if snapshot is None:
        notes_auto.append(
            "No repository analysis snapshot exists, so import relationships could not be used. Analyze the repository for better evidence."
        )
    if pr is None:
        notes_auto.append("No pull request is linked, so failures could not be correlated with modified files.")
    inv = Investigation(
        repository_id=repo.id,
        test_run_id=run.id,
        regression_report_id=report.id if report else None,
        created_by_id=user.id,
        title=body.title or f"{len(failing)} failing test(s) in run #{run.id}" + (f" (PR #{pr.number})" if pr else ""),
        failure_groups=[
            {
                "signature": g.signature,
                "exception_type": g.exception_type,
                "sample_message": g.sample_message,
                "tests": g.tests,
                "frames": g.frames[:15],
            }
            for g in groups
        ],
        suspected_causes=suspects,
        debugging_steps=debugging_steps(groups, suspects, run.framework),
        notes=[{"author_id": None, "at": utcnow().isoformat(), "text": n, "system": True} for n in notes_auto],
    )
    db.add(inv)
    db.commit()
    return inv


@router.get("/repositories/{repo_id}/investigations", response_model=list[InvestigationOut])
def list_investigations(
    repo_id: int,
    response: Response,
    page: Page = Depends(page_params()),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[Investigation]:
    repo = get_repo_for_user(db, user, repo_id)
    stmt = select(Investigation).where(Investigation.repository_id == repo.id).order_by(Investigation.id.desc())
    return paginate(db, stmt, page, response)


@router.get("/investigations/{inv_id}", response_model=InvestigationOut)
def get_investigation(inv_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> Investigation:
    return _investigation_for(db, user, inv_id)


class ConfirmIn(BaseModel):
    cause: str = Field(min_length=10, max_length=5000)
    evidence: str = Field(min_length=20, max_length=10000, description="How the cause was verified (experiment and result)")


@router.post("/investigations/{inv_id}/confirm", response_model=InvestigationOut)
def confirm_cause(inv_id: int, body: ConfirmIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> Investigation:
    inv = _investigation_for(db, user, inv_id, Role.member)
    inv.confirmed_cause = body.cause
    inv.confirmation_evidence = body.evidence
    inv.confirmed_by_id = user.id
    inv.confirmed_at = utcnow()
    inv.status = InvestigationStatus.root_cause_confirmed
    record_audit(db, "investigation.confirm", user_id=user.id, target_type="investigation", target_id=inv.id)
    db.commit()
    return inv


class NoteIn(BaseModel):
    text: str = Field(min_length=1, max_length=5000)


@router.post("/investigations/{inv_id}/notes", response_model=InvestigationOut)
def add_note(inv_id: int, body: NoteIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> Investigation:
    inv = _investigation_for(db, user, inv_id, Role.member)
    inv.notes = [*inv.notes, {"author_id": user.id, "at": utcnow().isoformat(), "text": body.text}]
    db.commit()
    return inv


class StatusIn(BaseModel):
    status: InvestigationStatus


@router.patch("/investigations/{inv_id}", response_model=InvestigationOut)
def set_status(inv_id: int, body: StatusIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> Investigation:
    inv = _investigation_for(db, user, inv_id, Role.member)
    if body.status == InvestigationStatus.root_cause_confirmed and not inv.confirmed_cause:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Use the confirm endpoint, which requires evidence")
    inv.status = body.status
    db.commit()
    return inv
