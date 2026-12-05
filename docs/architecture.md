# Architecture

CodeForge is a **modular monolith**: one FastAPI process with clearly separated domain packages that share a database, plus an optional Celery worker for long jobs.

```
Browser (React SPA)
   │  same-origin /api (cookie session + CSRF header)
   ▼
FastAPI app ── app/main.py (CORS, security headers, request-id logging, /api/health)
   ├── authentication/     users, orgs, memberships (RBAC), GitHub OAuth, audit log, notifications
   ├── repositories/       connected repositories, snapshots, file/symbol storage, explorer & search API
   ├── repository_analysis/ archive reader, Tree-sitter parsers, analyzer, lexical search
   ├── task_management/    projects, tasks, acceptance criteria, events, task↔PR comparison
   ├── code_review/        PR import, diff parsing, review engine, findings, comments, verdicts
   ├── testing_engine/     JUnit/coverage parsing, Docker sandbox runner, regression comparison
   ├── debugging/          failure grouping, suspect ranking, investigations
   ├── analytics/          metric computation and dashboard
   ├── integrations/github.py   the only module that talks to GitHub
   └── common/             config, db, security, deps (authz), jobs, rate limiting, audit
          │
          ├── SQLAlchemy 2 ──► PostgreSQL (production) / SQLite (local, tests)
          └── jobs.dispatch ─► Celery + Redis when CODEFORGE_REDIS_URL is set,
                               otherwise an in-process thread pool
```

## Request flow

1. The SPA calls `/api/...` on its own origin. In development Vite proxies to `localhost:8000`; in production the frontend host (Vercel rewrite or the nginx container) proxies to the API, so the session cookie is first-party.
2. `common/deps.get_current_user` authenticates via the `codeforge_session` HttpOnly cookie (or a Bearer token) and enforces the CSRF header on unsafe methods.
3. Every resource lookup goes through an organization membership check (`membership_for` / `require_org_role`). Non-members receive **404** (existence is not disclosed); members with insufficient role receive **403**.

## Background jobs

`common/jobs.py` exposes `@register(name)` and `dispatch(name, **kwargs)`. Registered jobs:

| Job | Purpose |
|---|---|
| `analyze_snapshot` | Download the GitHub tarball for a ref, parse it, store files/symbols/summary |
| `run_review` | Run the review engine over a pull request's diff |
| `sandbox_test_run` | Clone at a SHA and run the test command in a locked-down container |

Job state is stored on the owning row (`status`, `error`, timestamps), and the UI polls it. With `CODEFORGE_JOBS_INLINE=1` (tests) jobs run synchronously.

## Repository analysis pipeline

1. `integrations/github.download_tarball` downloads the archive, enforcing `max_archive_bytes`.
2. `repository_analysis/archive.read_tarball` reads members **in memory only**: no extraction to disk, no symlinks, no execution, and limits on file count, extracted bytes and per-file parse size. Vendored and generated paths are skipped.
3. `parsers.py` uses Tree-sitter (Python, JavaScript, TypeScript, TSX, Go, Java) to extract symbols, imports and cyclomatic complexity.
4. `analyzer.py` resolves imports to repository files and builds the module graph. It also finds cycles (Tarjan SCC), entry points, frameworks from manifests, layer classification and hot spots, and writes a templated architecture summary.
5. Search (`search.py`) is lexical: it tokenizes identifiers by camelCase and snake_case, stems words, expands synonyms, and ranks symbol names above paths and docstrings. It reports which terms matched.

## Review engine

`code_review/engine.review_changes(files)` runs these analyzers:

- line rules (regex rules that are aware of the language)
- AST structure checks: swallowed exceptions, complexity, long functions, calls inside loops
- compatibility checks: removed or changed public symbols, deleted files
- duplication: normalized 6-line windows
- a test-coverage heuristic
- Semgrep, optionally

Findings are anchored to **added lines only** and deduplicated by fingerprint. They carry what, why, evidence, a suggested fix, a confidence level, and the analyzer that produced them. A verdict of `approve` is refused while high or critical findings are open, or when the review is stale because the PR head moved.

## Regression analysis

`testing_engine/regression.compare_runs(base, head)` classifies each test as newly failing, still failing, fixed, added or removed. For new failures it lists related changes: files in the PR that the failing test imports or that share name tokens with it. The verdict is `regressions_found`, `no_regressions_detected` or `inconclusive`. Examples of inconclusive results:

- one of the runs did not execute any tests
- one of the runs errored
- the two runs share no tests

## Debugging

`debugging/analysis.py`:

- Groups failures by normalized signature (exception type plus the message with numbers, paths and ids masked).
- Maps stack frames to repository paths.
- Ranks suspect files using these weights:

| Evidence | Weight |
|---|---|
| Stack frame match | 3 |
| Changed line in a stack frame | +4 |
| Test imports a changed module | 2 |
| Name overlap | 1 |
| Changed in the PR | 1 |
| Shared across failure groups | +1 per group |

Strength is labelled strong, moderate or weak. Suspects are always presented as hypotheses.
