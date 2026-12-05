# CodeForge

CodeForge is a software-engineering platform that answers six questions with evidence instead of opinion:

| Question | Module | How it is answered |
|---|---|---|
| Do I understand this codebase? | Repository intelligence | Tree-sitter parsing of a GitHub archive: languages, frameworks, entry points, symbols, import graph, cycles, architecture summary, natural-language code search |
| What exactly needs to be implemented? | Task workspace | Projects and tasks with acceptance criteria, expected file scopes and a full change history |
| Does this change satisfy the requirement? | Task ↔ PR comparison | Expected files vs. files changed in the linked pull request; criteria can only be marked met with written evidence |
| Has it introduced bugs or security risks? | Automated code review | Deterministic rules (security, reliability, performance, maintainability), complexity, duplication, breaking-API detection and optional Semgrep, reported only on changed lines |
| Did existing behavior break? | Testing & regression analysis | JUnit/coverage ingestion or sandboxed execution; baseline-vs-change comparison separates new failures from pre-existing ones |
| What is the most likely cause of a failure? | Debugging investigations | Failure grouping, stack-frame mapping, ranked *suspected* causes with stated evidence; a root cause is only "confirmed" by a person with verification notes |
| Is quality improving? | Engineering analytics | Individually defined metrics with sample sizes; missing data is reported as missing, never estimated |

No AI model is used for any finding, ranking or metric: every result is reproducible from the stored inputs and the documented rules.

## Repository layout

```
backend/     FastAPI modular monolith (Python 3.13+), Alembic migrations, pytest suite
frontend/    React 19 + TypeScript + Vite + Tailwind SPA, vitest + Playwright tests
docs/        Architecture, database, API, security, testing, deployment, limitations
.github/     CI: lint, tests on SQLite and PostgreSQL, migration check, e2e, Docker builds
docker-compose.yml   Full local stack (PostgreSQL, Redis, API, Celery worker, frontend)
```

## Quick start (no Docker)

Requirements: Python 3.13+, Node 22+.

```powershell
cd backend
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\python run_dev.py          # migrates SQLite and serves http://localhost:8000
```

```powershell
cd frontend
npm install
npm run dev                               # http://localhost:5173 (proxies /api to :8000)
```

Open http://localhost:5173, create an account and connect a public repository such as `pallets/itsdangerous`.
GitHub sign-in and private repositories need a GitHub OAuth app (see [docs/deployment.md](docs/deployment.md)).

## Full stack with Docker

```powershell
docker compose up --build                 # http://localhost:8080
```

## Tests

```powershell
cd backend;  .venv\Scripts\ruff check . ; .venv\Scripts\pytest
cd frontend; npx tsc -b; npm run lint; npx vitest run; npx playwright test
```

See [docs/testing.md](docs/testing.md) for what each suite covers.

## Documentation

- [Architecture](docs/architecture.md)
- [Database schema](docs/database.md)
- [API](docs/api.md) (interactive OpenAPI at `/api/docs`)
- [Security](docs/security.md)
- [Testing](docs/testing.md)
- [Deployment](docs/deployment.md)
- [Known limitations](docs/limitations.md)
