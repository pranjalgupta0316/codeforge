"""Repository snapshot job: download -> analyze -> persist."""

import logging

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.authentication.service import github_token_for_user
from app.common.audit import notify
from app.common.config import get_settings
from app.common.db import SessionLocal, utcnow
from app.common.jobs import register
from app.integrations import github
from app.repositories.models import CodeSymbol, JobStatus, Repository, RepositorySnapshot, SourceFile
from app.repository_analysis.analyzer import AnalysisResult, analyze_files
from app.repository_analysis.archive import read_tarball

logger = logging.getLogger("codeforge.analysis")


def persist_analysis(db: Session, snapshot: RepositorySnapshot, result: AnalysisResult) -> None:
    db.execute(delete(SourceFile).where(SourceFile.snapshot_id == snapshot.id))
    for rec in result.files:
        source = SourceFile(
            snapshot_id=snapshot.id,
            path=rec.path,
            language=rec.language,
            size_bytes=rec.size_bytes,
            line_count=rec.line_count,
            is_test=rec.is_test,
            doc=rec.doc,
            imports=rec.imports,
            internal_deps=rec.internal_deps,
        )
        db.add(source)
        db.flush()
        db.add_all(
            CodeSymbol(
                file_id=source.id,
                snapshot_id=snapshot.id,
                name=s.name[:300],
                kind=s.kind,
                parent=s.parent,
                line_start=s.line_start,
                line_end=s.line_end,
                signature=s.signature,
                doc=s.doc,
                complexity=s.complexity,
            )
            for s in rec.symbols
        )
    snapshot.summary = result.summary


@register("analyze_snapshot")
def run_snapshot(snapshot_id: int) -> None:
    settings = get_settings()
    with SessionLocal() as db:
        snapshot = db.get(RepositorySnapshot, snapshot_id)
        if snapshot is None:
            return
        repo: Repository = snapshot.repository
        snapshot.status = JobStatus.running
        snapshot.started_at = utcnow()
        db.commit()
        try:
            token = github_token_for_user(db, repo.connected_by_id)
            sha = github.resolve_ref(repo.full_name, snapshot.ref, token)
            snapshot.commit_sha = sha
            data = github.download_tarball(repo.full_name, sha, token, settings.max_archive_bytes)
            archive = read_tarball(
                data,
                max_files=settings.max_files_analyzed,
                max_total_bytes=settings.max_extracted_bytes,
                max_file_bytes=max(settings.max_file_bytes_parsed * 5, 2_000_000),
            )
            result = analyze_files(archive.files, archive.skipped, archive.truncated, max_parse_bytes=settings.max_file_bytes_parsed)
            persist_analysis(db, snapshot, result)
            snapshot.status = JobStatus.succeeded
            snapshot.finished_at = utcnow()
            notify(
                db,
                repo.connected_by_id,
                "analysis.completed",
                f"Analysis of {repo.full_name}@{snapshot.ref} completed",
                f"/app/repositories/{repo.id}",
            )
            db.commit()
        except Exception as exc:  # noqa: BLE001 - every failure must be recorded on the snapshot
            db.rollback()
            snapshot = db.get(RepositorySnapshot, snapshot_id)
            if snapshot is None:
                return
            snapshot.status = JobStatus.failed
            snapshot.finished_at = utcnow()
            snapshot.error = str(exc)[:1000] if isinstance(exc, github.GitHubError) else f"Analysis failed: {type(exc).__name__}"
            notify(
                db,
                repo.connected_by_id,
                "analysis.failed",
                f"Analysis of {repo.full_name} failed: {snapshot.error}",
                f"/app/repositories/{repo.id}",
            )
            db.commit()
            logger.exception("snapshot %s failed", snapshot_id)
