"""Engineering quality metrics.

Each metric is reported individually with its definition, sample size and data series.
When there is not enough data the value is null and the status says so: nothing is
estimated or invented, and there is no blended "quality score".
"""

import statistics
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.authentication.models import User
from app.code_review.models import FindingStatus, PullRequest, ReviewFinding, ReviewSession, Severity
from app.common.db import get_db
from app.common.deps import get_current_user, user_org_ids
from app.debugging.models import Investigation
from app.repositories.models import Deployment, DeploymentStatus, Repository
from app.task_management.models import Project, Task, TaskKind, TaskStatus
from app.testing_engine.models import RegressionReport, RunStatus, TestRun

router = APIRouter(prefix="/api", tags=["analytics"])


def _metric(
    key: str,
    label: str,
    definition: str,
    value: float | int | None,
    unit: str,
    sample: int,
    series: list | None = None,
    reason: str | None = None,
) -> dict:
    return {
        "key": key,
        "label": label,
        "definition": definition,
        "unit": unit,
        "value": value,
        "sample_size": sample,
        "series": series or [],
        "status": "ok" if value is not None else "insufficient_data",
        "reason": reason if value is None else None,
    }


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


@router.get("/analytics")
def analytics(
    repository_id: int | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    org_ids = user_org_ids(db, user)
    repo_stmt = select(Repository.id).where(Repository.organization_id.in_(org_ids))
    if repository_id is not None:
        repo_stmt = repo_stmt.where(Repository.id == repository_id)
    repo_ids = list(db.scalars(repo_stmt))
    if repository_id is not None and not repo_ids:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    until = _aware(until) if until else datetime.now(UTC)
    since = _aware(since) if since else until - timedelta(days=90)

    def in_range(col):  # type: ignore[no-untyped-def]
        return (col >= since) & (col <= until)

    # --- Tests ---
    runs = list(
        db.scalars(
            select(TestRun)
            .where(TestRun.repository_id.in_(repo_ids), TestRun.status == RunStatus.completed, in_range(TestRun.created_at))
            .order_by(TestRun.created_at)
        )
    )
    executed = [r for r in runs if (r.total - r.skipped) > 0]
    pass_series = [
        {"t": r.created_at.isoformat(), "v": round(100 * r.passed / (r.total - r.skipped), 2), "run_id": r.id, "ref": r.ref}
        for r in executed
    ]
    pass_rate = _metric(
        "test_pass_rate",
        "Test pass rate",
        "passed / (total - skipped) for the most recent completed test run in range; series shows every completed run.",
        pass_series[-1]["v"] if pass_series else None,
        "%",
        len(executed),
        pass_series,
        "No completed test runs with executed tests in range.",
    )
    cov_runs = [r for r in runs if r.coverage_percent is not None]
    coverage = _metric(
        "test_coverage",
        "Line coverage",
        "Line coverage reported by the coverage tool (Cobertura/JaCoCo/LCOV) for the most recent run that included a coverage report.",
        cov_runs[-1].coverage_percent if cov_runs else None,
        "%",
        len(cov_runs),
        [{"t": r.created_at.isoformat(), "v": r.coverage_percent, "run_id": r.id} for r in cov_runs],
        "No run in range included a coverage report.",
    )

    # --- Reviews ---
    pr_ids = list(db.scalars(select(PullRequest.id).where(PullRequest.repository_id.in_(repo_ids))))
    latest_review_ids = list(
        db.scalars(
            select(func.max(ReviewSession.id))
            .where(ReviewSession.pull_request_id.in_(pr_ids), ReviewSession.status == "succeeded")
            .group_by(ReviewSession.pull_request_id)
        )
    )
    open_critical = (
        db.scalar(
            select(func.count())
            .select_from(ReviewFinding)
            .where(
                ReviewFinding.review_id.in_(latest_review_ids),
                ReviewFinding.status == FindingStatus.open,
                ReviewFinding.severity.in_([Severity.critical, Severity.high]),
            )
        )
        or 0
    )
    open_crit_metric = _metric(
        "open_critical_findings",
        "Open high/critical findings",
        "Count of findings with severity high or critical and status open, in the latest successful review of each imported pull request (current state, not date-filtered).",
        open_critical if latest_review_ids else None,
        "findings",
        len(latest_review_ids),
        None,
        "No pull request has a completed review yet.",
    )
    reviews_in_range = list(
        db.scalars(
            select(ReviewSession)
            .where(ReviewSession.pull_request_id.in_(pr_ids), ReviewSession.status == "succeeded", in_range(ReviewSession.created_at))
            .order_by(ReviewSession.created_at)
        )
    )
    dup_series = [
        {"t": r.created_at.isoformat(), "v": sum(f.rule_id == "DUPLICATION" for f in r.findings), "review_id": r.id}
        for r in reviews_in_range
    ]
    duplication = _metric(
        "code_duplication",
        "Duplicated blocks in reviewed changes",
        "Number of duplicated code blocks (>= 6 identical added lines) detected per review; value is the total across reviews in range.",
        sum(p["v"] for p in dup_series) if dup_series else None,
        "blocks",
        len(dup_series),
        dup_series,
        "No completed reviews in range.",
    )
    decided = list(
        db.scalars(
            select(ReviewFinding).where(
                ReviewFinding.review_id.in_([r.id for r in reviews_in_range]), ReviewFinding.decided_at.is_not(None)
            )
        )
    )
    hours = [(_aware(f.decided_at) - _aware(f.created_at)).total_seconds() / 3600 for f in decided if f.decided_at]
    resolution = _metric(
        "review_resolution_time",
        "Median finding resolution time",
        "Median hours between a finding being reported and a reviewer accepting, rejecting or dismissing it (findings from reviews in range).",
        round(statistics.median(hours), 2) if hours else None,
        "hours",
        len(hours),
        None,
        "No findings have been decided yet.",
    )
    finding_breakdown = dict(
        db.execute(
            select(ReviewFinding.category, func.count())
            .where(ReviewFinding.review_id.in_([r.id for r in reviews_in_range]))
            .group_by(ReviewFinding.category)
        ).all()
    )

    # --- Regressions ---
    reports = list(
        db.scalars(
            select(RegressionReport)
            .where(RegressionReport.repository_id.in_(repo_ids), in_range(RegressionReport.created_at))
            .order_by(RegressionReport.created_at)
        )
    )
    conclusive = [r for r in reports if r.verdict != "inconclusive"]
    regressions = [r for r in conclusive if r.verdict == "regressions_found"]
    regression_frequency = _metric(
        "regression_frequency",
        "Regression frequency",
        "Share of conclusive regression reports (baseline vs change) that found at least one newly failing test.",
        round(100 * len(regressions) / len(conclusive), 1) if conclusive else None,
        "%",
        len(conclusive),
        [{"t": r.created_at.isoformat(), "v": len(r.newly_failing), "report_id": r.id} for r in conclusive],
        "No conclusive regression reports in range.",
    )
    deployments = list(
        db.scalars(
            select(Deployment)
            .where(Deployment.repository_id.in_(repo_ids), Deployment.environment == "production", in_range(Deployment.deployed_at))
            .order_by(Deployment.deployed_at)
        )
    )
    failed_deployments = [d for d in deployments if d.status == DeploymentStatus.failure]
    change_failure = _metric(
        "change_failure_rate",
        "Change failure rate",
        "Share of production deployments reported as failed (caused an incident, rollback or hotfix) (DORA).",
        round(100 * len(failed_deployments) / len(deployments), 1) if deployments else None,
        "%",
        len(deployments),
        [
            {"t": d.deployed_at.isoformat(), "v": 1 if d.status == DeploymentStatus.failure else 0, "deployment_id": d.id}
            for d in deployments
        ],
        "No production deployments reported in range. Report them from CI with POST /api/repositories/{id}/deployments.",
    )

    # --- Issues ---
    projects = list(db.scalars(select(Project.id).where(Project.organization_id.in_(org_ids))))
    tasks = list(db.scalars(select(Task).where(Task.project_id.in_(projects), in_range(Task.created_at))))
    if repository_id is not None:
        tasks = [t for t in tasks if t.repository_id == repository_id]
    weekly: dict[str, dict[str, int]] = {}
    for t in tasks:
        week = (t.created_at - timedelta(days=t.created_at.weekday())).date().isoformat()
        bucket = weekly.setdefault(week, {"created": 0, "bugs": 0, "done": 0})
        bucket["created"] += 1
        bucket["bugs"] += t.kind == TaskKind.bug
        bucket["done"] += t.status == TaskStatus.done
    issue_trend = _metric(
        "issue_trend",
        "Open bugs",
        "Bugs created in range that are not done or cancelled; series groups created tasks by ISO week (Monday).",
        sum(1 for t in tasks if t.kind == TaskKind.bug and t.status not in (TaskStatus.done, TaskStatus.cancelled)) if tasks else None,
        "bugs",
        len(tasks),
        [{"t": w, **v} for w, v in sorted(weekly.items())],
        "No tasks created in range.",
    )
    investigations = (
        db.scalar(
            select(func.count())
            .select_from(Investigation)
            .where(Investigation.repository_id.in_(repo_ids), in_range(Investigation.created_at))
        )
        or 0
    )

    return {
        "range": {"since": since.isoformat(), "until": until.isoformat()},
        "repository_ids": repo_ids,
        "metrics": [pass_rate, coverage, open_crit_metric, duplication, resolution, regression_frequency, change_failure, issue_trend],
        "breakdowns": {
            "findings_by_category": {k.value if hasattr(k, "value") else k: v for k, v in finding_breakdown.items()},
            "investigations": investigations,
        },
    }


@router.get("/dashboard")
def dashboard(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    org_ids = user_org_ids(db, user)
    repo_ids = list(db.scalars(select(Repository.id).where(Repository.organization_id.in_(org_ids))))
    project_ids = list(db.scalars(select(Project.id).where(Project.organization_id.in_(org_ids))))
    pr_ids = list(db.scalars(select(PullRequest.id).where(PullRequest.repository_id.in_(repo_ids))))
    my_tasks = list(
        db.scalars(
            select(Task)
            .where(
                Task.project_id.in_(project_ids), Task.assignee_id == user.id, Task.status.notin_([TaskStatus.done, TaskStatus.cancelled])
            )
            .order_by(Task.updated_at.desc())
            .limit(10)
        )
    )
    recent_runs = list(db.scalars(select(TestRun).where(TestRun.repository_id.in_(repo_ids)).order_by(TestRun.id.desc()).limit(5)))
    pending_reviews = list(
        db.scalars(
            select(ReviewSession)
            .where(ReviewSession.pull_request_id.in_(pr_ids), ReviewSession.verdict.is_(None), ReviewSession.status == "succeeded")
            .order_by(ReviewSession.id.desc())
            .limit(5)
        )
    )
    return {
        "counts": {
            "repositories": len(repo_ids),
            "projects": len(project_ids),
            "open_tasks": db.scalar(
                select(func.count())
                .select_from(Task)
                .where(Task.project_id.in_(project_ids), Task.status.notin_([TaskStatus.done, TaskStatus.cancelled]))
            )
            or 0,
            "pull_requests": len(pr_ids),
            "reviews_awaiting_verdict": len(pending_reviews),
            "open_investigations": db.scalar(
                select(func.count())
                .select_from(Investigation)
                .where(Investigation.repository_id.in_(repo_ids), Investigation.status == "open")
            )
            or 0,
        },
        "my_tasks": [
            {"id": t.id, "title": t.title, "status": t.status.value, "priority": t.priority.value, "project_id": t.project_id}
            for t in my_tasks
        ],
        "recent_runs": [
            {
                "id": r.id,
                "repository_id": r.repository_id,
                "ref": r.ref,
                "status": r.status.value,
                "passed": r.passed,
                "failed": r.failed + r.errors,
                "total": r.total,
                "created_at": r.created_at,
            }
            for r in recent_runs
        ],
        "pending_reviews": [
            {
                "id": r.id,
                "pull_request_id": r.pull_request_id,
                "title": r.pull_request.title,
                "number": r.pull_request.number,
                "findings": len(r.findings),
            }
            for r in pending_reviews
        ],
    }
