"""Pull-request import and review job."""

import logging
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.authentication.service import github_token_for_user
from app.code_review.engine import ChangedFile, review_changes
from app.code_review.models import (
    FindingCategory,
    FindingSource,
    PullRequest,
    PullRequestFile,
    ReviewFinding,
    ReviewSession,
    Severity,
)
from app.common.audit import notify
from app.common.db import SessionLocal
from app.common.jobs import register
from app.integrations import github
from app.repositories.models import Repository
from app.repository_analysis.parsers import grammar_for

logger = logging.getLogger("codeforge.review")
MAX_CONTENT_FETCHES = 60


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


def import_pull_request(db: Session, repo: Repository, number: int, token: str | None) -> PullRequest:
    data = github.get_pull(repo.full_name, number, token)
    files = github.list_pull_files(repo.full_name, number, token)
    pr = db.scalar(select(PullRequest).where(PullRequest.repository_id == repo.id, PullRequest.number == number))
    if pr is None:
        pr = PullRequest(repository_id=repo.id, number=number)
        db.add(pr)
    pr.title = data["title"][:400]
    pr.body = data.get("body")
    pr.author_login = (data.get("user") or {}).get("login")
    pr.state = "merged" if data.get("merged_at") else data.get("state", "open")
    pr.base_ref = data["base"]["ref"]
    pr.head_ref = data["head"]["ref"]
    pr.base_sha = data["base"]["sha"]
    pr.head_sha = data["head"]["sha"]
    pr.html_url = data.get("html_url")
    pr.additions = data.get("additions", 0)
    pr.deletions = data.get("deletions", 0)
    pr.github_updated_at = _dt(data.get("updated_at"))
    pr.files.clear()
    db.flush()
    for f in files:
        pr.files.append(
            PullRequestFile(
                path=f["filename"],
                previous_path=f.get("previous_filename"),
                status=f.get("status", "modified"),
                additions=f.get("additions", 0),
                deletions=f.get("deletions", 0),
                patch=f.get("patch"),
            )
        )
    db.flush()
    return pr


def _coerce(enum_cls, value: str, default):  # type: ignore[no-untyped-def]
    try:
        return enum_cls(value)
    except ValueError:
        return default


@register("run_review")
def run_review(review_id: int) -> None:
    with SessionLocal() as db:
        review = db.get(ReviewSession, review_id)
        if review is None:
            return
        pr = review.pull_request
        repo = db.get(Repository, pr.repository_id)
        if repo is None:
            return
        review.status = "running"
        db.commit()
        try:
            token = github_token_for_user(db, repo.connected_by_id)
            changed: list[ChangedFile] = []
            fetches = 0
            for f in pr.files:
                cf = ChangedFile(path=f.path, status=f.status, patch=f.patch, previous_path=f.previous_path)
                if grammar_for(f.path) and fetches < MAX_CONTENT_FETCHES:
                    if f.status != "removed":
                        cf.head_content = github.get_file_text(repo.full_name, f.path, review.head_sha, token)
                        fetches += 1
                    if f.status in ("modified", "removed", "renamed"):
                        cf.base_content = github.get_file_text(repo.full_name, f.previous_path or f.path, pr.base_sha, token)
                        fetches += 1
                changed.append(cf)
            findings, analyzers = review_changes(changed)
            for item in findings:
                review.findings.append(
                    ReviewFinding(
                        fingerprint=item.fingerprint,
                        source=_coerce(FindingSource, item.source, FindingSource.static),
                        rule_id=item.rule_id,
                        title=item.title,
                        category=_coerce(FindingCategory, item.category, FindingCategory.security),
                        severity=_coerce(Severity, item.severity, Severity.low),
                        file_path=item.file_path,
                        line_start=item.line_start,
                        line_end=item.line_end,
                        explanation=item.explanation,
                        impact=item.impact,
                        reproduction=item.reproduction,
                        suggestion=item.suggestion,
                        evidence=item.evidence,
                        confidence=item.confidence,
                    )
                )
            review.analyzers = analyzers + (
                [f"content fetch capped at {MAX_CONTENT_FETCHES} files"] if fetches >= MAX_CONTENT_FETCHES else []
            )
            review.status = "succeeded"
            notify(
                db,
                review.created_by_id,
                "review.completed",
                f"Review of {repo.full_name}#{pr.number} finished with {len(findings)} finding(s)",
                f"/app/reviews/{review.id}",
            )
            db.commit()
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            review = db.get(ReviewSession, review_id)
            if review is None:
                return
            review.status = "failed"
            review.error = str(exc)[:1000] if isinstance(exc, github.GitHubError) else f"Review failed: {type(exc).__name__}"
            db.commit()
            logger.exception("review %s failed", review_id)
