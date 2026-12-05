# Database schema

The schema is managed by Alembic (`backend/alembic/versions`). CI applies the migrations to a fresh PostgreSQL database and runs `alembic check` to prove the models and migrations agree. The same check runs against SQLite in the pytest suite.

All tables have `id` (integer PK) and most have `created_at`/`updated_at` (UTC). JSON columns use the portable `JSON` type (JSONB-compatible on PostgreSQL).

| Table | Purpose | References |
|---|---|---|
| `users` | Accounts (Argon2 password hash optional for GitHub-only users) | |
| `github_accounts` | Linked GitHub identity; access token encrypted with Fernet | users |
| `organizations` | Tenancy boundary; every user gets a personal org | |
| `memberships` | User ↔ org with role `owner` > `admin` > `member` > `viewer` | users, organizations |
| `audit_events` | Security-relevant actions (actor, action, target, IP, metadata) | users, organizations |
| `notifications` | In-app notifications (job finished, etc.) | users |
| `repositories` | Connected GitHub repository, owned by an org; webhook nonce and last delivery | organizations, users |
| `repository_tokens` | CI upload tokens: name, SHA-256 hash, prefix, last used, revoked | repositories, users |
| `repository_snapshots` | One analysis of one commit; status, summary JSON, counts | repositories |
| `source_files` | File path, language, size, LOC, content (bounded), imports | repository_snapshots |
| `code_symbols` | Functions/classes/methods with spans, signature, complexity | repository_snapshots, source_files |
| `projects` | Task containers, optionally tied to a repository | organizations, repositories |
| `tasks` | Title, type, status, priority, requirements, expected files, linked PR | projects, repositories, pull_requests, users |
| `acceptance_criteria` | Criterion text, met flag, evidence (required when met) | tasks |
| `task_events` | Field-level change history | tasks, users |
| `pull_requests` | Imported PR metadata, base/head SHAs | repositories |
| `pull_request_files` | Per-file patch and stats | pull_requests |
| `review_sessions` | One review run of one head SHA; status, verdict, analyzers used | pull_requests, users |
| `review_findings` | Rule, severity, category, location, explanation, evidence, fix, confidence, fingerprint, decision + note | review_sessions, users |
| `review_comments` | Line comments, optionally attached to a finding | review_sessions, review_findings, users |
| `test_runs` | Uploaded or sandbox run: source, SHA, counts, coverage, environment, log | repositories, pull_requests, users |
| `deployments` | Deployment reported by CI: environment, success/failure, SHA, ref, time, reporter | repositories, users |
| `test_case_results` | Per-test status, duration, message, stack trace | test_runs |
| `regression_reports` | Baseline vs change comparison and verdict | repositories, test_runs, pull_requests, users |
| `investigations` | Failure groups, suspected causes, steps, notes, confirmed cause + evidence | repositories, test_runs, regression_reports, users |

Cascades: deleting a repository removes its snapshots, PRs, reviews, test runs, reports and investigations. Deleting a snapshot removes its files and symbols.
