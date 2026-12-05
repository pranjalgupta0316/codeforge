# Known limitations

These are stated plainly so nobody mistakes an absent feature for a passing one.

- **Languages:** structural parsing covers Python, JavaScript, TypeScript, TSX, Go and Java. Other languages (Kotlin, Rust, Ruby, ...) are counted (LOC, language share) but have no symbols, imports or complexity. Most review rules are Python/JS-specific; Go and Java files get the language-neutral checks (complexity, function length, hard-coded secrets, duplication, removed or changed public API).
- **Search is lexical.** It uses identifier-aware tokens, stemming and a synonym table. There are no embeddings, so queries whose words do not appear in code identifiers, paths or docstrings will miss.
- **Import resolution:**
  - Python modules plus relative and `@/` JS/TS imports are resolved.
  - Go imports are resolved through the module path in each `go.mod`; an import links to every non-test file of that package.
  - Java imports (single-type, wildcard and static) are resolved by fully-qualified name under any source root. Same-package references need no import, so they do not appear as dependencies.
  - `tsconfig*.json` / `jsconfig.json` `paths` and `baseUrl` are resolved, following relative `extends` inside the repository; `extends` from npm packages (e.g. `@tsconfig/node20`) are not read. Without a config, `@/` and `~/` are assumed to mean `src/`.
  - Dynamic imports are not.
- **The review engine is rule-based.** It finds the patterns it has rules for. It does not reason about business logic, and its confidence labels reflect how specific each rule is, not measured precision. Semgrep is used only when installed on the worker.
- **Sandbox execution** needs a Docker daemon on the worker host. Typical PaaS free tiers (including the documented Render setup) do not provide one, so the deployed instance relies on uploaded CI reports. The sandbox detects pytest, jest, vitest, `go test`, Maven and Gradle setups at the repository root and up to two folder levels down (for example `backend/` and `web/`), runs up to 4 of them one after another with the time limit shared between them, and combines their results. A folder with its own setup is not searched further, so a root Maven/Gradle build runs its modules itself. Java coverage is picked up only if the project already generates a JaCoCo XML report, and coverage from several stacks is combined only when each report includes line counts.
- **Change failure rate** depends on CI reporting deployments (`POST /api/repositories/{id}/deployments`). Only `production` deployments count, and a deployment counts as failed only when it is reported or later marked as `failure`; CodeForge cannot detect incidents by itself.
- **API tokens:** the only token type is the repository-scoped CI upload token. There are no general-purpose personal API tokens.
- **Webhooks:** only `pull_request` events (opened, synchronize, reopened, ready_for_review) are acted on; push events to branches without a PR are ignored. Each repository's webhook is added by hand in GitHub (there is no GitHub App that installs it automatically).
- **Organizations:** members are added by the email of an existing account. There are no email invitations, because no mail provider is configured.
- **Rate limits:** without Redis the limiter is per process, which is weaker with several API replicas.
- **Unauthenticated GitHub access** is limited to 60 requests/hour per server IP. Linking GitHub uses the user's own quota (5,000/hour).
- **Free hosting:** the free Render instance sleeps when idle, so the first request after a pause can take about a minute.
