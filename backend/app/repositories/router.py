"""Repository connection, listing and analysis endpoints."""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.authentication.models import Role, User
from app.authentication.service import github_token_for_user
from app.common.audit import record_audit
from app.common.db import get_db
from app.common.deps import client_ip, get_current_user, personal_org_id, require_org_role, user_org_ids
from app.common.jobs import dispatch
from app.common.pagination import Page, page_params, paginate
from app.integrations import github
from app.repositories.models import CodeSymbol, JobStatus, Repository, RepositorySnapshot, SourceFile
from app.repository_analysis.analyzer import module_documentation
from app.repository_analysis.search import SearchDoc, search

router = APIRouter(prefix="/api", tags=["repositories"])

FULL_NAME_PATTERN = r"^[A-Za-z0-9_.\-]{1,100}/[A-Za-z0-9_.\-]{1,100}$"


def get_repo_for_user(db: Session, user: User, repo_id: int, minimum: Role = Role.viewer) -> Repository:
    repo = db.get(Repository, repo_id)
    if repo is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    require_org_role(db, user, repo.organization_id, minimum)
    return repo


def get_snapshot_for_user(db: Session, user: User, snapshot_id: int) -> RepositorySnapshot:
    snapshot = db.get(RepositorySnapshot, snapshot_id)
    if snapshot is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    get_repo_for_user(db, user, snapshot.repository_id)
    return snapshot


def _github_error(exc: github.GitHubError) -> HTTPException:
    code = exc.status_code if exc.status_code in (400, 401, 403, 404, 413, 429) else 502
    return HTTPException(code, str(exc))


class SnapshotBrief(BaseModel):
    id: int
    ref: str
    commit_sha: str | None
    status: JobStatus
    error: str | None
    created_at: datetime
    finished_at: datetime | None


class RepositoryOut(BaseModel):
    id: int
    organization_id: int
    full_name: str
    description: str | None
    default_branch: str
    is_private: bool
    primary_language: str | None
    stars: int
    html_url: str | None
    pushed_at: datetime | None
    created_at: datetime
    latest_snapshot: SnapshotBrief | None = None


def _repo_out(repo: Repository, snapshot: RepositorySnapshot | None) -> RepositoryOut:
    out = RepositoryOut.model_validate(repo, from_attributes=True)
    if snapshot is not None:
        out.latest_snapshot = SnapshotBrief.model_validate(snapshot, from_attributes=True)
    return out


def _latest_snapshot(db: Session, repo_id: int, succeeded_only: bool = False) -> RepositorySnapshot | None:
    stmt = select(RepositorySnapshot).where(RepositorySnapshot.repository_id == repo_id)
    if succeeded_only:
        stmt = stmt.where(RepositorySnapshot.status == JobStatus.succeeded)
    return db.scalar(stmt.order_by(RepositorySnapshot.id.desc()).limit(1))


# ---------- GitHub discovery ----------


class GitHubRepoOut(BaseModel):
    full_name: str
    description: str | None
    private: bool
    language: str | None
    stargazers_count: int
    pushed_at: str | None
    default_branch: str


@router.get("/github/repos", response_model=list[GitHubRepoOut])
def list_github_repos(
    page: int = Query(1, ge=1, le=50), user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> list[dict]:
    token = github_token_for_user(db, user.id)
    if token is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Connect your GitHub account first")
    try:
        return github.list_user_repos(token, page=page)
    except github.GitHubError as exc:
        raise _github_error(exc) from exc


# ---------- Repositories ----------


class ConnectIn(BaseModel):
    full_name: str = Field(pattern=FULL_NAME_PATTERN)
    organization_id: int | None = None
    analyze: bool = True


@router.post("/repositories", response_model=RepositoryOut, status_code=201)
def connect_repository(
    body: ConnectIn, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> RepositoryOut:
    org_id = body.organization_id or personal_org_id(db, user)
    require_org_role(db, user, org_id, Role.member)
    token = github_token_for_user(db, user.id)
    try:
        data = github.get_repo(body.full_name, token)
    except github.GitHubError as exc:
        raise _github_error(exc) from exc
    existing = db.scalar(
        select(Repository).where(Repository.organization_id == org_id, func.lower(Repository.full_name) == data["full_name"].lower())
    )
    if existing is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Repository already connected")
    repo = Repository(
        organization_id=org_id,
        connected_by_id=user.id,
        github_id=data.get("id"),
        full_name=data["full_name"],
        description=data.get("description"),
        default_branch=data.get("default_branch") or "main",
        is_private=bool(data.get("private")),
        primary_language=data.get("language"),
        stars=data.get("stargazers_count") or 0,
        html_url=data.get("html_url"),
        pushed_at=datetime.fromisoformat(data["pushed_at"].replace("Z", "+00:00")) if data.get("pushed_at") else None,
    )
    db.add(repo)
    db.flush()
    record_audit(
        db,
        "repository.connect",
        user_id=user.id,
        organization_id=org_id,
        target_type="repository",
        target_id=repo.id,
        ip_address=client_ip(request),
        details={"full_name": repo.full_name},
    )
    snapshot = None
    if body.analyze:
        snapshot = RepositorySnapshot(repository_id=repo.id, ref=repo.default_branch)
        db.add(snapshot)
    db.commit()
    if snapshot is not None:
        dispatch("analyze_snapshot", snapshot.id)
        db.refresh(snapshot)
    return _repo_out(repo, snapshot)


@router.get("/repositories", response_model=list[RepositoryOut])
def list_repositories(
    response: Response,
    organization_id: int | None = None,
    page: Page = Depends(page_params(100, 500)),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[RepositoryOut]:
    org_ids = user_org_ids(db, user)
    if organization_id is not None:
        if organization_id not in org_ids:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
        org_ids = [organization_id]
    stmt = select(Repository).where(Repository.organization_id.in_(org_ids)).order_by(Repository.full_name, Repository.id)
    repos = paginate(db, stmt, page, response)
    return [_repo_out(r, _latest_snapshot(db, r.id)) for r in repos]


@router.get("/repositories/{repo_id}", response_model=RepositoryOut)
def get_repository(repo_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> RepositoryOut:
    repo = get_repo_for_user(db, user, repo_id)
    return _repo_out(repo, _latest_snapshot(db, repo.id))


@router.delete("/repositories/{repo_id}", status_code=204)
def disconnect_repository(
    repo_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> Response:
    repo = get_repo_for_user(db, user, repo_id, Role.admin)
    record_audit(
        db,
        "repository.disconnect",
        user_id=user.id,
        organization_id=repo.organization_id,
        target_type="repository",
        target_id=repo.id,
        ip_address=client_ip(request),
        details={"full_name": repo.full_name},
    )
    db.delete(repo)
    db.commit()
    return Response(status_code=204)


class AnalyzeIn(BaseModel):
    ref: str | None = Field(default=None, max_length=200, pattern=r"^[A-Za-z0-9_.\-/]+$")


@router.post("/repositories/{repo_id}/analyze", response_model=SnapshotBrief, status_code=202)
def analyze_repository(
    repo_id: int, body: AnalyzeIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> RepositorySnapshot:
    repo = get_repo_for_user(db, user, repo_id, Role.member)
    running = db.scalar(
        select(RepositorySnapshot.id).where(
            RepositorySnapshot.repository_id == repo.id, RepositorySnapshot.status.in_([JobStatus.queued, JobStatus.running])
        )
    )
    if running is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "An analysis is already in progress")
    snapshot = RepositorySnapshot(repository_id=repo.id, ref=body.ref or repo.default_branch)
    db.add(snapshot)
    db.commit()
    dispatch("analyze_snapshot", snapshot.id)
    db.refresh(snapshot)
    return snapshot


@router.get("/repositories/{repo_id}/snapshots", response_model=list[SnapshotBrief])
def list_snapshots(
    repo_id: int,
    response: Response,
    page: Page = Depends(page_params()),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[RepositorySnapshot]:
    repo = get_repo_for_user(db, user, repo_id)
    stmt = select(RepositorySnapshot).where(RepositorySnapshot.repository_id == repo.id).order_by(RepositorySnapshot.id.desc())
    return paginate(db, stmt, page, response)


class SnapshotOut(SnapshotBrief):
    repository_id: int
    summary: dict


@router.get("/snapshots/{snapshot_id}", response_model=SnapshotOut)
def get_snapshot(snapshot_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> RepositorySnapshot:
    return get_snapshot_for_user(db, user, snapshot_id)


class FileBrief(BaseModel):
    path: str
    language: str | None
    line_count: int
    size_bytes: int
    is_test: bool
    symbol_count: int


@router.get("/snapshots/{snapshot_id}/files", response_model=list[FileBrief])
def list_files(snapshot_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[FileBrief]:
    snapshot = get_snapshot_for_user(db, user, snapshot_id)
    counts = dict(
        db.execute(select(CodeSymbol.file_id, func.count()).where(CodeSymbol.snapshot_id == snapshot.id).group_by(CodeSymbol.file_id)).all()
    )
    files = db.scalars(select(SourceFile).where(SourceFile.snapshot_id == snapshot.id).order_by(SourceFile.path))
    return [
        FileBrief(
            path=f.path,
            language=f.language,
            line_count=f.line_count,
            size_bytes=f.size_bytes,
            is_test=f.is_test,
            symbol_count=counts.get(f.id, 0),
        )
        for f in files
    ]


class SymbolOut(BaseModel):
    id: int
    name: str
    kind: str
    parent: str | None
    line_start: int
    line_end: int
    signature: str | None
    doc: str | None
    complexity: int


class FileDetail(BaseModel):
    path: str
    language: str | None
    line_count: int
    is_test: bool
    doc: str | None
    imports: list[str]
    internal_deps: list[str]
    dependents: list[str]
    symbols: list[SymbolOut]
    documentation: str
    content: str | None
    content_unavailable_reason: str | None = None


@router.get("/snapshots/{snapshot_id}/file", response_model=FileDetail)
def get_file(
    snapshot_id: int,
    path: str = Query(..., max_length=1000),
    include_content: bool = True,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FileDetail:
    snapshot = get_snapshot_for_user(db, user, snapshot_id)
    source = db.scalar(select(SourceFile).where(SourceFile.snapshot_id == snapshot.id, SourceFile.path == path))
    if source is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "File not in snapshot")
    # Dependents: files whose resolved internal deps include this path (JSON scan in Python for portability).
    dependents = [
        p
        for p, deps in db.execute(select(SourceFile.path, SourceFile.internal_deps).where(SourceFile.snapshot_id == snapshot.id)).all()
        if path in (deps or [])
    ]
    symbols = [SymbolOut.model_validate(s, from_attributes=True) for s in sorted(source.symbols, key=lambda s: s.line_start)]
    content = None
    reason = None
    if include_content:
        repo = snapshot.repository
        try:
            content = github.get_file_text(
                repo.full_name,
                path,
                snapshot.commit_sha or snapshot.ref,
                github_token_for_user(db, repo.connected_by_id),
                max_bytes=400_000,
            )
            if content is None:
                reason = "File is binary, too large, or no longer available"
        except github.GitHubError as exc:
            reason = str(exc)
    return FileDetail(
        path=source.path,
        language=source.language,
        line_count=source.line_count,
        is_test=source.is_test,
        doc=source.doc,
        imports=source.imports,
        internal_deps=source.internal_deps,
        dependents=sorted(dependents),
        symbols=symbols,
        documentation=module_documentation(
            source.path, source.doc, [s.model_dump() for s in symbols], source.internal_deps, sorted(dependents)
        ),
        content=content,
        content_unavailable_reason=reason,
    )


@router.get("/snapshots/{snapshot_id}/search")
def search_code(
    snapshot_id: int,
    q: str = Query(..., min_length=1, max_length=200),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    snapshot = get_snapshot_for_user(db, user, snapshot_id)
    rows = db.execute(
        select(CodeSymbol, SourceFile.path)
        .join(SourceFile, CodeSymbol.file_id == SourceFile.id)
        .where(CodeSymbol.snapshot_id == snapshot.id)
        .limit(50_000)
    ).all()
    docs = [
        SearchDoc(
            key=f"s{sym.id}",
            name=sym.name,
            path=path,
            doc=sym.doc,
            payload={
                "type": "symbol",
                "name": sym.name,
                "kind": sym.kind,
                "parent": sym.parent,
                "path": path,
                "line": sym.line_start,
                "signature": sym.signature,
                "doc": (sym.doc or "")[:200] or None,
            },
        )
        for sym, path in rows
    ]
    files = db.execute(select(SourceFile.path, SourceFile.doc).where(SourceFile.snapshot_id == snapshot.id)).all()
    docs += [
        SearchDoc(
            key=f"f{p}",
            name=p.rsplit("/", 1)[-1],
            path=p,
            doc=d,
            payload={"type": "file", "name": p.rsplit("/", 1)[-1], "path": p, "line": 1, "doc": (d or "")[:200] or None},
        )
        for p, d in files
    ]
    return {"query": q, "method": "lexical (identifier-aware tokens with synonym expansion)", "results": search(docs, q)}


@router.get("/snapshots/{snapshot_id}/definitions", response_model=list[dict])
def find_definitions(
    snapshot_id: int,
    name: str = Query(..., min_length=1, max_length=300),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    """Jump-to-definition: where is a symbol with this exact name defined?"""
    snapshot = get_snapshot_for_user(db, user, snapshot_id)
    rows = db.execute(
        select(CodeSymbol, SourceFile.path)
        .join(SourceFile, CodeSymbol.file_id == SourceFile.id)
        .where(CodeSymbol.snapshot_id == snapshot.id, CodeSymbol.name == name)
        .limit(50)
    ).all()
    return [{"path": p, "line": s.line_start, "kind": s.kind, "parent": s.parent, "signature": s.signature} for s, p in rows]
