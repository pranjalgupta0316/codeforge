# Security

## Authentication and sessions
- Passwords are hashed with Argon2id (`argon2-cffi`). A password must be at least 10 characters.
- Sessions are HS256 JWTs in the `codeforge_session` cookie:
  - The cookie is HttpOnly and SameSite=Lax.
  - It is Secure in production (`CODEFORGE_COOKIE_SECURE=true` is enforced at startup).
  - It expires after 12 h by default.
- GitHub OAuth uses a random `state` stored in a short-lived HttpOnly cookie and compared in constant time. GitHub access tokens are encrypted at rest with Fernet and never returned by the API.
- An OAuth login whose email matches an existing password account is **not** auto-linked. That would allow account takeover through an unverified email. The user must sign in and link from Settings.
- Post-login redirects accept only in-app relative paths, which prevents open redirects.

## CSRF
Cookie-authenticated unsafe requests require the `X-CodeForge-CSRF` header. Browsers cannot attach custom headers to cross-site form posts, and CORS restricts cross-origin XHR to the configured origins.

## Authorization (RBAC)
- Every resource belongs to an organization, and every handler resolves the caller's membership first.
- Roles:
  - `viewer` can read.
  - `member` can create and change tasks, reviews and runs.
  - `admin` can manage repositories and members.
  - `owner` can manage everything.
- Non-members get 404, so resource existence is not leaked.
- Tests cover cross-organization isolation for repositories, tasks, reviews, test runs and investigations.

## Rate limiting
Auth endpoints use a fixed-window limit per IP and route, defaulting to 10/min. It runs in Redis when configured, otherwise in memory per process.

## GitHub webhooks
- `POST /api/webhooks/github/{repo_id}` needs no session; it is authenticated only by the `X-Hub-Signature-256` HMAC, compared in constant time. Unknown repositories, disabled webhooks and bad signatures all get the same 401.
- The secret is `HMAC-SHA256(server secret key, repo id + random nonce)`. Only the nonce is stored, the secret is shown once, and rotating the nonce revokes the old secret immediately.
- Payloads over 5 MB are rejected while streaming. The payload must name the same repository, and the pull request is re-fetched from the GitHub API rather than trusted from the payload.

## CI upload tokens
- Format `cf_` + 32 random bytes (URL-safe). Only the SHA-256 hash and a 10-character prefix are stored; the plaintext is shown once.
- Each token is bound to one repository and accepted only by `POST /api/repositories/{id}/test-runs/upload` and `POST /api/repositories/{id}/deployments`. Any other endpoint ignores it, and a token for another repository, a revoked token or an unknown token gets 401.
- Admins create and revoke tokens; `last_used_at` is recorded, and the run records which token uploaded it.

## Account deletion and data export
- `GET /api/auth/me/export` returns your profile, memberships, comments, decisions, task events, notifications and audit events as JSON.
- `DELETE /api/auth/me` requires typing `DELETE` and, for password accounts, the password. It deletes your personal organization and any organization you are the only member of. Work in shared organizations (reviews, tasks, runs) stays, with the author set to null. Deletion is refused while you are the only owner of an organization that has other members.

## Audit log
Successful and failed logins, registration, password changes, GitHub link/unlink, organization creation, membership changes (add, role change, removal), account deletion, CI token create/revoke, webhook enable/rotate/disable, webhook-triggered reviews, repository connect/disconnect, pull-request imports, review verdicts, finding decisions and root-cause confirmations are written to `audit_events` with actor, IP and target.

## Repository content is untrusted
- Archives are read in memory:
  - They are never extracted to disk, and symlinks and special files are ignored.
  - Size limits apply to the archive, the extracted total, the file count and each parsed file.
- Repository code is **never executed** by analysis or review.
- File content is rendered as text in the UI. Markdown is rendered by a small renderer that HTML-escapes everything and only allows `http(s)` links.
- JUnit and coverage XML are parsed with `defusedxml`, which blocks entity-expansion and XXE.

## Sandboxed test execution (opt-in)
When `CODEFORGE_SANDBOX_ENABLED=true` and a Docker daemon is available, tests run in a container with these restrictions:
- `--network none` during the test phase. Network is used only for dependency installation.
- `--cap-drop ALL`, `--security-opt no-new-privileges`, and a read-only root filesystem with a tmpfs workspace.
- A non-root user (1000).
- CPU, memory, PID and wall-clock limits.

Dependency caches (Go modules, Maven, Gradle) are kept inside the run's temporary work directory, never shared between runs. For Maven and Gradle the install phase compiles the tests and resolves the test runtime (with network); the test phase then runs offline.

Without Docker the API returns 503 and asks the user to upload CI reports instead. It never runs code on the host.

## HTTP hardening
- Security headers are set on every API response:
  - `X-Content-Type-Options`
  - `X-Frame-Options: DENY`
  - `Referrer-Policy`
  - `Permissions-Policy`
  - HSTS in production
- The frontend host adds a Content-Security-Policy (`frontend/vercel.json`).
- Startup fails in production when any of these are missing or weak: the secret key, a non-SQLite database, secure cookies.

## Secrets
No secrets are committed. `.env*` files are git-ignored except `.env.example`. Production secrets live in the hosting provider's environment settings.
