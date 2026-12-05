"""Pull requests, review sessions, findings, inline comments and approval."""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.authentication.models import Role, User
from app.authentication.service import github_token_for_user
from app.code_review.diff import parse_patch
from app.code_review.models import (
    FindingStatus,
    PullRequest,
    ReviewComment,
    ReviewFinding,
    ReviewSession,
    ReviewVerdict,
    Severity,
)
from app.code_review.service import import_pull_request
from app.common.audit import record_audit
from app.common.db import get_db, utcnow
from app.common.deps import client_ip, get_current_user
from app.common.jobs import dispatch
from app.common.pagination import Page, page_params, paginate
from app.integrations import github
from app.repositories.router import _github_error, get_repo_for_user

router = APIRouter(prefix="/api", tags=["code review"])


def _pr_for(db: Session, user: User, pr_id: int, minimum: Role = Role.viewer) -> PullRequest:
    pr = db.get(PullRequest, pr_id)
    if pr is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    get_repo_for_user(db, user, pr.repository_id, minimum)
    return pr


def _review_for(db: Session, user: User, review_id: int, minimum: Role = Role.viewer) -> ReviewSession:
    review = db.get(ReviewSession, review_id)
    if review is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    _pr_for(db, user, review.pull_request_id, minimum)
    return review


class GitHubPullOut(BaseModel):
    number: int
    title: str
    state: str
    user: str | None
    head_ref: str
    base_ref: str
    updated_at: str | None
    imported_id: int | None


@router.get("/repositories/{repo_id}/github-pulls", response_model=list[GitHubPullOut])
def list_github_pulls(
    repo_id: int,
    state: str = Query("open", pattern="^(open|closed|all)$"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[GitHubPullOut]:
    repo = get_repo_for_user(db, user, repo_id)
    try:
        pulls = github.list_pulls(repo.full_name, github_token_for_user(db, repo.connected_by_id), state=state)
    except github.GitHubError as exc:
        raise _github_error(exc) from exc
    imported = dict(db.execute(select(PullRequest.number, PullRequest.id).where(PullRequest.repository_id == repo.id)).all())
    return [
        GitHubPullOut(
            number=p["number"],
            title=p["title"],
            state=p["state"],
            user=(p.get("user") or {}).get("login"),
            head_ref=p["head"]["ref"],
            base_ref=p["base"]["ref"],
            updated_at=p.get("updated_at"),
            imported_id=imported.get(p["number"]),
        )
        for p in pulls
    ]


class PullOut(BaseModel):
    id: int
    repository_id: int
    number: int
    title: str
    body: str | None
    author_login: str | None
    state: str
    base_ref: str
    head_ref: str
    base_sha: str
    head_sha: str
    html_url: str | None
    additions: int
    deletions: int
    created_at: datetime
    latest_review: dict | None = None


def _pull_out(pr: PullRequest) -> PullOut:
    out = PullOut.model_validate(pr, from_attributes=True)
    if pr.reviews:
        r = pr.reviews[0]
        out.latest_review = {
            "id": r.id,
            "status": r.status,
            "verdict": r.verdict.value if r.verdict else None,
            "open_findings": sum(f.status == FindingStatus.open for f in r.findings),
            "total_findings": len(r.findings),
        }
    return out


class ImportIn(BaseModel):
    number: int = Field(ge=1)
    start_review: bool = True


@router.post("/repositories/{repo_id}/pulls", response_model=PullOut, status_code=201)
def import_pull(
    repo_id: int, body: ImportIn, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> PullOut:
    repo = get_repo_for_user(db, user, repo_id, Role.member)
    try:
        pr = import_pull_request(db, repo, body.number, github_token_for_user(db, repo.connected_by_id))
    except github.GitHubError as exc:
        raise _github_error(exc) from exc
    record_audit(
        db,
        "pull_request.import",
        user_id=user.id,
        organization_id=repo.organization_id,
        target_type="pull_request",
        target_id=pr.id,
        ip_address=client_ip(request),
    )
    review = None
    if body.start_review:
        review = ReviewSession(pull_request_id=pr.id, head_sha=pr.head_sha, created_by_id=user.id)
        db.add(review)
    db.commit()
    if review is not None:
        dispatch("run_review", review.id)
    db.expire_all()  # the job may have run (inline/thread) in another session
    return _pull_out(pr)


@router.get("/repositories/{repo_id}/pulls", response_model=list[PullOut])
def list_pulls(
    repo_id: int,
    response: Response,
    page: Page = Depends(page_params(100, 500)),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[PullOut]:
    repo = get_repo_for_user(db, user, repo_id)
    stmt = select(PullRequest).where(PullRequest.repository_id == repo.id).order_by(PullRequest.number.desc())
    return [_pull_out(p) for p in paginate(db, stmt, page, response)]


class DiffLineOut(BaseModel):
    kind: str
    old_line: int | None
    new_line: int | None
    text: str


class PullFileOut(BaseModel):
    path: str
    previous_path: str | None
    status: str
    additions: int
    deletions: int
    lines: list[DiffLineOut]
    patch_available: bool


class PullDetail(PullOut):
    files: list[PullFileOut]
    reviews: list[dict]


@router.get("/pulls/{pr_id}", response_model=PullDetail)
def get_pull(pr_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> PullDetail:
    pr = _pr_for(db, user, pr_id)
    base = _pull_out(pr).model_dump()
    files = [
        PullFileOut(
            path=f.path,
            previous_path=f.previous_path,
            status=f.status,
            additions=f.additions,
            deletions=f.deletions,
            lines=[DiffLineOut(**vars(d)) for d in parse_patch(f.patch)],
            patch_available=f.patch is not None,
        )
        for f in pr.files
    ]
    reviews = [
        {
            "id": r.id,
            "status": r.status,
            "head_sha": r.head_sha,
            "created_at": r.created_at,
            "verdict": r.verdict.value if r.verdict else None,
            "findings": len(r.findings),
        }
        for r in pr.reviews
    ]
    return PullDetail(**base, files=files, reviews=reviews)


@router.post("/pulls/{pr_id}/refresh", response_model=PullOut)
def refresh_pull(pr_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> PullOut:
    pr = _pr_for(db, user, pr_id, Role.member)
    repo = get_repo_for_user(db, user, pr.repository_id, Role.member)
    try:
        pr = import_pull_request(db, repo, pr.number, github_token_for_user(db, repo.connected_by_id))
    except github.GitHubError as exc:
        raise _github_error(exc) from exc
    db.commit()
    return _pull_out(pr)


@router.post("/pulls/{pr_id}/reviews", status_code=202)
def start_review(pr_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    pr = _pr_for(db, user, pr_id, Role.member)
    review = ReviewSession(pull_request_id=pr.id, head_sha=pr.head_sha, created_by_id=user.id)
    db.add(review)
    db.commit()
    dispatch("run_review", review.id)
    return {"id": review.id, "status": review.status}


class FindingOut(BaseModel):
    id: int
    source: str
    rule_id: str
    title: str
    category: str
    severity: Severity
    file_path: str
    line_start: int
    line_end: int
    explanation: str
    impact: str
    reproduction: str | None
    suggestion: str
    evidence: str
    confidence: float | None
    status: FindingStatus
    decided_by_id: int | None
    decided_at: datetime | None
    decision_note: str | None
    verification: str = "deterministic rule match"


class CommentOut(BaseModel):
    id: int
    author_id: int | None
    created_at: datetime
    file_path: str | None
    line: int | None
    finding_id: int | None
    body: str


class ReviewOut(BaseModel):
    id: int
    pull_request_id: int
    head_sha: str
    status: str
    error: str | None
    analyzers: list
    verdict: ReviewVerdict | None
    verdict_by_id: int | None
    verdict_at: datetime | None
    verdict_note: str | None
    created_at: datetime
    findings: list[FindingOut]
    comments: list[CommentOut]
    is_stale: bool = False


@router.get("/reviews/{review_id}", response_model=ReviewOut)
def get_review(review_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> ReviewOut:
    review = _review_for(db, user, review_id)
    out = ReviewOut.model_validate(review, from_attributes=True)
    for f in out.findings:
        if f.source == "ai":
            f.verification = "AI suggestion - unverified"
        elif f.source == "semgrep":
            f.verification = "Semgrep rule match"
    out.is_stale = review.head_sha != review.pull_request.head_sha
    return out


class FindingDecisionIn(BaseModel):
    status: FindingStatus
    note: str | None = Field(default=None, max_length=5000)


@router.patch("/findings/{finding_id}", response_model=FindingOut)
def decide_finding(
    finding_id: int, body: FindingDecisionIn, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> ReviewFinding:
    finding = db.get(ReviewFinding, finding_id)
    if finding is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    review = _review_for(db, user, finding.review_id, Role.member)
    if (
        body.status in (FindingStatus.rejected, FindingStatus.dismissed)
        and finding.severity in (Severity.critical, Severity.high)
        and not body.note
    ):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Rejecting or dismissing a high/critical finding requires a note explaining why")
    finding.status = body.status
    finding.decision_note = body.note
    finding.decided_by_id = user.id if body.status != FindingStatus.open else None
    finding.decided_at = utcnow() if body.status != FindingStatus.open else None
    record_audit(
        db,
        "finding.decision",
        user_id=user.id,
        target_type="finding",
        target_id=finding.id,
        ip_address=client_ip(request),
        details={"status": body.status.value, "review_id": review.id},
    )
    db.commit()
    return finding


class CommentIn(BaseModel):
    body: str = Field(min_length=1, max_length=10000)
    file_path: str | None = Field(default=None, max_length=1000)
    line: int | None = Field(default=None, ge=0)
    finding_id: int | None = None


@router.post("/reviews/{review_id}/comments", response_model=CommentOut, status_code=201)
def add_comment(review_id: int, body: CommentIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> ReviewComment:
    review = _review_for(db, user, review_id, Role.member)
    if body.finding_id is not None and not any(f.id == body.finding_id for f in review.findings):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Finding does not belong to this review")
    comment = ReviewComment(
        review_id=review.id, author_id=user.id, body=body.body, file_path=body.file_path, line=body.line, finding_id=body.finding_id
    )
    db.add(comment)
    db.commit()
    return comment


class VerdictIn(BaseModel):
    verdict: ReviewVerdict
    note: str | None = Field(default=None, max_length=5000)


@router.post("/reviews/{review_id}/verdict", response_model=ReviewOut)
def submit_verdict(
    review_id: int, body: VerdictIn, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> ReviewOut:
    review = _review_for(db, user, review_id, Role.member)
    if review.status != "succeeded":
        raise HTTPException(status.HTTP_409_CONFLICT, "The automated review has not finished successfully")
    if body.verdict == ReviewVerdict.approve:
        blocking = [f for f in review.findings if f.status == FindingStatus.open and f.severity in (Severity.critical, Severity.high)]
        if blocking:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"{len(blocking)} open high/critical finding(s) must be accepted, rejected or dismissed before approval",
            )
        if review.head_sha != review.pull_request.head_sha:
            raise HTTPException(status.HTTP_409_CONFLICT, "The pull request changed since this review ran; start a new review")
    review.verdict = body.verdict
    review.verdict_note = body.note
    review.verdict_by_id = user.id
    review.verdict_at = utcnow()
    record_audit(
        db,
        "review.verdict",
        user_id=user.id,
        target_type="review",
        target_id=review.id,
        ip_address=client_ip(request),
        details={"verdict": body.verdict.value},
    )
    db.commit()
    return get_review(review_id, user, db)
