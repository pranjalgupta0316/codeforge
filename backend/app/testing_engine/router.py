"""Test runs (upload + sandbox), results, history and regression reports."""

from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.authentication.models import Role, User
from app.code_review.models import PullRequest
from app.common.db import get_db, utcnow
from app.common.deps import get_current_user
from app.common.jobs import dispatch
from app.common.pagination import Page, page_params, paginate
from app.repositories.router import get_repo_for_user
from app.repositories.tokens import UploadActor, upload_actor
from app.testing_engine.models import RegressionReport, RunSource, RunStatus, TestCaseResult, TestRun
from app.testing_engine.reports import ReportError, parse_coverage, parse_junit
from app.testing_engine.sandbox import sandbox_available
from app.testing_engine.service import apply_report, create_regression_report

router = APIRouter(prefix="/api", tags=["testing"])
MAX_UPLOAD_BYTES = 15 * 1024 * 1024


def _run_for(db: Session, user: User, run_id: int, minimum: Role = Role.viewer) -> TestRun:
    run = db.get(TestRun, run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    get_repo_for_user(db, user, run.repository_id, minimum)
    return run


def _pr_in_repo(db: Session, pr_id: int | None, repo_id: int) -> PullRequest | None:
    if pr_id is None:
        return None
    pr = db.get(PullRequest, pr_id)
    if pr is None or pr.repository_id != repo_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Pull request does not belong to this repository")
    return pr


class RunOut(BaseModel):
    id: int
    repository_id: int
    source: RunSource
    status: RunStatus
    ref: str
    commit_sha: str | None
    pull_request_id: int | None
    framework: str | None
    total: int
    passed: int
    failed: int
    errors: int
    skipped: int
    duration_seconds: float | None
    coverage_percent: float | None
    error_message: str | None
    created_at: datetime
    finished_at: datetime | None


class CaseOut(BaseModel):
    id: int
    test_id: str
    name: str
    classname: str | None
    file: str | None
    status: str
    duration_seconds: float | None
    message: str | None
    details: str | None


class RunDetail(RunOut):
    log: str | None
    environment: dict
    command: str | None
    cases: list[CaseOut]


async def _read_limited(upload: UploadFile) -> bytes:
    data = await upload.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "File exceeds 15 MB")
    return data


@router.post("/repositories/{repo_id}/test-runs/upload", response_model=RunOut, status_code=201)
async def upload_results(
    repo_id: int,
    junit: UploadFile = File(...),
    coverage: UploadFile | None = File(None),
    ref: str = Form(..., min_length=1, max_length=200),
    commit_sha: str | None = Form(None, max_length=64, pattern=r"^[0-9a-fA-F]{7,64}$"),
    pull_request_id: int | None = Form(None),
    command: str | None = Form(None, max_length=500),
    actor: UploadActor = Depends(upload_actor),
    db: Session = Depends(get_db),
) -> TestRun:
    repo = actor.repository
    _pr_in_repo(db, pull_request_id, repo.id)
    try:
        report = parse_junit(await _read_limited(junit))
        coverage_percent = parse_coverage(await _read_limited(coverage)) if coverage is not None and coverage.filename else None
    except ReportError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    run = TestRun(
        repository_id=repo.id,
        triggered_by_id=actor.user.id if actor.user else None,
        source=RunSource.upload,
        status=RunStatus.completed,
        ref=ref,
        commit_sha=commit_sha,
        pull_request_id=pull_request_id,
        command=command,
        coverage_percent=coverage_percent,
        started_at=utcnow(),
        finished_at=utcnow(),
        environment={
            "origin": "uploaded JUnit report",
            "filename": junit.filename,
            "uploaded_with": f"token {actor.token.name} ({actor.token.prefix}…)" if actor.token else "user session",
        },
    )
    apply_report(run, report)
    db.add(run)
    db.commit()
    return run


class SandboxRunIn(BaseModel):
    ref: str = Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9_.\-/]+$")
    pull_request_id: int | None = None


@router.get("/testing/capabilities")
def capabilities(user: User = Depends(get_current_user)) -> dict:
    return {"sandbox": sandbox_available(), "upload_formats": ["JUnit XML"], "coverage_formats": ["Cobertura XML", "JaCoCo XML", "LCOV"]}


@router.post("/repositories/{repo_id}/test-runs", response_model=RunOut, status_code=202)
def start_sandbox_run(repo_id: int, body: SandboxRunIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> TestRun:
    repo = get_repo_for_user(db, user, repo_id, Role.member)
    _pr_in_repo(db, body.pull_request_id, repo.id)
    if not sandbox_available():
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Sandboxed execution is not enabled on this deployment. Upload JUnit XML from your CI instead.",
        )
    run = TestRun(
        repository_id=repo.id,
        triggered_by_id=user.id,
        source=RunSource.sandbox,
        status=RunStatus.queued,
        ref=body.ref,
        pull_request_id=body.pull_request_id,
    )
    db.add(run)
    db.commit()
    dispatch("sandbox_test_run", run.id)
    return run


@router.get("/repositories/{repo_id}/test-runs", response_model=list[RunOut])
def list_runs(
    repo_id: int,
    response: Response,
    page: Page = Depends(page_params()),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[TestRun]:
    repo = get_repo_for_user(db, user, repo_id)
    return paginate(db, select(TestRun).where(TestRun.repository_id == repo.id).order_by(TestRun.id.desc()), page, response)


@router.get("/test-runs/{run_id}", response_model=RunDetail)
def get_run(run_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> TestRun:
    return _run_for(db, user, run_id)


@router.get("/repositories/{repo_id}/test-history")
def test_history(
    repo_id: int, test_id: str = Query(..., max_length=1000), user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    """Outcome of one test across runs, newest first, plus a simple flakiness signal."""
    repo = get_repo_for_user(db, user, repo_id)
    rows = db.execute(
        select(TestRun.id, TestRun.ref, TestRun.commit_sha, TestRun.created_at, TestCaseResult.status, TestCaseResult.duration_seconds)
        .join(TestCaseResult, TestCaseResult.run_id == TestRun.id)
        .where(TestRun.repository_id == repo.id, TestCaseResult.test_id == test_id)
        .order_by(TestRun.id.desc())
        .limit(100)
    ).all()
    history = [{"run_id": r[0], "ref": r[1], "commit_sha": r[2], "at": r[3], "status": r[4].value, "duration_seconds": r[5]} for r in rows]
    # Flaky signal: different outcomes for the same commit
    by_commit: dict[str, set[str]] = {}
    for h in history:
        if h["commit_sha"] and h["status"] != "skipped":
            by_commit.setdefault(h["commit_sha"], set()).add("fail" if h["status"] in ("failed", "error") else "pass")
    flaky_commits = [c for c, s in by_commit.items() if len(s) > 1]
    return {"test_id": test_id, "history": history, "flaky_commits": flaky_commits}


class RegressionIn(BaseModel):
    base_run_id: int
    head_run_id: int
    pull_request_id: int | None = None


class RegressionOut(BaseModel):
    id: int
    repository_id: int
    base_run_id: int
    head_run_id: int
    pull_request_id: int | None
    created_at: datetime
    newly_failing: list
    still_failing: list
    fixed: list
    added_tests: list
    removed_tests: list
    related_changes: dict
    verdict: str
    notes: list


@router.post("/repositories/{repo_id}/regressions", response_model=RegressionOut, status_code=201)
def create_regression(
    repo_id: int, body: RegressionIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> RegressionReport:
    repo = get_repo_for_user(db, user, repo_id, Role.member)
    if body.base_run_id == body.head_run_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choose two different runs")
    base, head = db.get(TestRun, body.base_run_id), db.get(TestRun, body.head_run_id)
    if base is None or head is None or base.repository_id != repo.id or head.repository_id != repo.id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Both runs must belong to this repository")
    pr = _pr_in_repo(db, body.pull_request_id or head.pull_request_id, repo.id)
    report = create_regression_report(db, base, head, pr, user.id)
    db.commit()
    return report


@router.get("/repositories/{repo_id}/regressions", response_model=list[RegressionOut])
def list_regressions(
    repo_id: int,
    response: Response,
    page: Page = Depends(page_params()),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[RegressionReport]:
    repo = get_repo_for_user(db, user, repo_id)
    stmt = select(RegressionReport).where(RegressionReport.repository_id == repo.id).order_by(RegressionReport.id.desc())
    return paginate(db, stmt, page, response)


@router.get("/regressions/{report_id}", response_model=RegressionOut)
def get_regression(report_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> RegressionReport:
    report = db.get(RegressionReport, report_id)
    if report is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    get_repo_for_user(db, user, report.repository_id)
    return report
