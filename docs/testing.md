# Testing

| Suite | Command | Covers |
|---|---|---|
| Backend lint | `ruff check . && ruff format --check .` (in `backend/`) | Style, bugbear, bandit-style security rules |
| Backend tests | `pytest` (in `backend/`) | See below |
| Frontend types | `npx tsc -b` | Strict TypeScript across the SPA |
| Frontend lint | `npm run lint` (oxlint) | React hooks, correctness |
| Frontend unit | `npx vitest run` | Diff pairing and hunk detection, redirect safety, API client CSRF/credentials/error mapping, login flow with mocked API |
| End-to-end | `npx playwright test` | Starts a throwaway API (fresh SQLite) and Vite; covers register, project, task with criteria, reload persistence, sign-out guard and sign-in redirect, on desktop and mobile viewports |

## Backend coverage
GitHub is replaced with an `httpx.MockTransport` fake (`tests/fake_github.py`) that serves a real tarball and a real PR diff, so the full pipeline runs: download, parse, analyze, review.

- **Auth:**
  - registration and login
  - CSRF enforcement
  - rate limiting
  - the OAuth state check
  - OAuth account creation and the no-auto-link rule
  - password change
- **RBAC:** cross-organization 404s; viewer/member role limits.
- **Analysis:**
  - symbols, imports and complexity for Python/TS
  - import resolution and cycles
  - search ranking
  - archive limits
- **Review:**
  - each security rule fires on positive samples and not on safe ones
  - changed-line scoping
  - deduplication
  - breaking-change detection
  - approval blocked by open high findings
  - stale reviews
  - notes required to dismiss
- **Testing:**
  - JUnit (pytest/jest) and Cobertura/JaCoCo/LCOV/Go cover profile parsing
  - monorepo stack detection and combined JUnit/coverage results
  - tsconfig/jsconfig path aliases
  - malicious XML rejected
  - regression classification and verdicts
  - upload limits
  - sandbox 503 without Docker
  - sandbox plans for go test, Maven and Gradle; a separate CI job (`sandbox`, `pytest -m docker`) runs real sample projects for each through Docker
  - deployments and change failure rate
- **Debugging:**
  - signature normalization
  - frame mapping
  - suspect ranking
  - confirmation requires evidence
- **Tasks and analytics:**
  - change comparison
  - criteria evidence
  - event history
  - metrics with `insufficient_data`
- **Migrations:** `alembic upgrade head` followed by `alembic check` on a fresh database.

CI runs the backend suite twice, on SQLite and on PostgreSQL 17, then applies the migrations to PostgreSQL and checks them for drift.

## Verified manually (local, 2026-12-04)
These steps were performed in the browser against the real GitHub API:
- Connected `pallets/itsdangerous`. The analysis produced 50 files, 1,729 LOC and an import graph.
- Natural-language search ranked `verify_signature` first.
- Imported open PR #428. The review produced one accurate finding: source changed without tests.
- Checked the mobile layout.
