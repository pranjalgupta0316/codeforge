"""Test run persistence, sandbox job and regression report creation."""

import logging

from sqlalchemy.orm import Session

from app.authentication.service import github_token_for_user
from app.code_review.models import PullRequest
from app.common.audit import notify
from app.common.config import get_settings
from app.common.db import SessionLocal, utcnow
from app.common.jobs import register
from app.integrations import github
from app.repositories.models import Repository
from app.testing_engine.models import CaseStatus, RegressionReport, RunStatus, TestCaseResult, TestRun
from app.testing_engine.regression import CaseView, ChangedFileView, compare_runs
from app.testing_engine.reports import ParsedReport, ReportError, parse_coverage, parse_junit
from app.testing_engine.sandbox import SandboxUnavailable, run_in_sandbox

logger = logging.getLogger("codeforge.testing")


def apply_report(run: TestRun, report: ParsedReport) -> None:
    run.cases.clear()
    for c in report.cases:
        run.cases.append(
            TestCaseResult(
                test_id=c.test_id,
                name=c.name,
                classname=c.classname,
                file=c.file,
                status=CaseStatus(c.status),
                duration_seconds=c.duration_seconds,
                message=c.message,
                details=c.details,
            )
        )
    counts = report.counts
    run.total, run.passed, run.failed, run.errors, run.skipped = (
        counts["total"],
        counts["passed"],
        counts["failed"],
        counts["error"],
        counts["skipped"],
    )
    run.duration_seconds = report.duration_seconds
    run.framework = run.framework or report.framework


@register("sandbox_test_run")
def run_sandbox_job(run_id: int) -> None:
    with SessionLocal() as db:
        run = db.get(TestRun, run_id)
        if run is None:
            return
        repo = db.get(Repository, run.repository_id)
        if repo is None:
            return
        run.status = RunStatus.running
        run.started_at = utcnow()
        db.commit()
        try:
            token = github_token_for_user(db, repo.connected_by_id)
            sha = github.resolve_ref(repo.full_name, run.ref, token)
            run.commit_sha = sha
            archive = github.download_tarball(repo.full_name, sha, token, get_settings().max_archive_bytes)
            result = run_in_sandbox(archive)
            run.log = result.log
            run.environment = result.environment
            if result.junit_xml is None:
                run.status = RunStatus.error
                run.error_message = "Tests did not produce a JUnit report" + (
                    " (timed out)" if result.timed_out else f" (exit code {result.exit_code})"
                )
            else:
                apply_report(run, parse_junit(result.junit_xml))
                if result.coverage_percent is not None:
                    run.coverage_percent = result.coverage_percent
                elif result.coverage:
                    try:
                        run.coverage_percent = parse_coverage(result.coverage)
                    except ReportError:
                        pass
                run.status = RunStatus.completed
        except (SandboxUnavailable, github.GitHubError, ReportError) as exc:
            run.status = RunStatus.error
            run.error_message = str(exc)[:2000]
        except Exception as exc:  # noqa: BLE001
            logger.exception("sandbox run %s crashed", run_id)
            run.status = RunStatus.error
            run.error_message = f"Internal error: {type(exc).__name__}"
        run.finished_at = utcnow()
        notify(
            db,
            run.triggered_by_id,
            "test_run.finished",
            f"Test run #{run.id} on {repo.full_name}@{run.ref}: {run.status.value}",
            f"/app/test-runs/{run.id}",
        )
        db.commit()


def create_regression_report(db: Session, base: TestRun, head: TestRun, pull_request: PullRequest | None, user_id: int) -> RegressionReport:
    changed = [ChangedFileView(f.path, f.additions, f.deletions) for f in pull_request.files] if pull_request else None
    as_view = lambda c: CaseView(c.test_id, c.status.value, c.file, c.classname, c.message, c.details)  # noqa: E731
    if base.status != RunStatus.completed or head.status != RunStatus.completed:
        result = {
            "newly_failing": [],
            "still_failing": [],
            "fixed": [],
            "added_tests": [],
            "removed_tests": [],
            "related_changes": {},
            "verdict": "inconclusive",
            "notes": ["Both runs must have completed (an errored run has no reliable results)."],
        }
    else:
        result = compare_runs([as_view(c) for c in base.cases], [as_view(c) for c in head.cases], changed)
    if pull_request and base.commit_sha and base.commit_sha != pull_request.base_sha:
        result["notes"].append(
            f"Baseline run commit {base.commit_sha[:10]} is not the PR base commit {pull_request.base_sha[:10]}; differences may include other changes."
        )
    if pull_request and head.commit_sha and head.commit_sha != pull_request.head_sha:
        result["notes"].append(f"Head run commit {head.commit_sha[:10]} is not the PR head commit {pull_request.head_sha[:10]}.")
    report = RegressionReport(
        repository_id=head.repository_id,
        base_run_id=base.id,
        head_run_id=head.id,
        pull_request_id=pull_request.id if pull_request else None,
        created_by_id=user_id,
        **result,
    )
    db.add(report)
    db.flush()
    return report
