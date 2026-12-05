import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { useAuth } from '../hooks/useAuth'
import { Logo } from '../layouts/AppLayout'

const FEATURES: { title: string; body: string; icon: ReactNode }[] = [
  {
    title: 'Repository intelligence',
    body: 'Map languages, frameworks, entry points, modules and import graphs with Tree-sitter. Search code in plain words.',
    icon: <path d="M4 6h16M4 12h10M4 18h6" />,
  },
  {
    title: 'Evidence-based review',
    body: '30+ deterministic rules for injection, secrets, unsafe deserialization, complexity, duplication and breaking API changes.',
    icon: <path d="M5 12l4 4 10-10" />,
  },
  {
    title: 'Regression analysis',
    body: 'Compare a baseline test run with the change. New failures are separated from pre-existing ones and linked to related files.',
    icon: <path d="M4 18l5-6 4 3 7-9" />,
  },
  {
    title: 'Debugging investigations',
    body: 'Failures grouped by signature, stack frames mapped to code, and suspects ranked by stated evidence. You confirm the cause.',
    icon: <path d="M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM21 21l-5-5" />,
  },
  {
    title: 'Task workspace',
    body: 'Acceptance criteria and expected files per task. Link a pull request and see what was expected against what changed.',
    icon: <path d="M9 6h11M9 12h11M9 18h11M4 6h.01M4 12h.01M4 18h.01" />,
  },
  {
    title: 'Honest analytics',
    body: 'Pass rate, coverage, open findings and resolution time, each with its definition and sample size. No blended score.',
    icon: <path d="M5 20V10M12 20V4M19 20v-7" />,
  },
]

const STEPS = [
  { n: '1', title: 'Connect a repository', body: 'Any public GitHub repository by name, or your private ones after linking GitHub.' },
  { n: '2', title: 'Import pull requests and test results', body: 'Run a review on a pull request and upload JUnit and coverage reports from your CI.' },
  { n: '3', title: 'Decide with evidence', body: 'Every finding cites the code. Approval is blocked while high-severity findings are open.' },
]

function Icon({ children }: { children: ReactNode }) {
  return (
    <span className="flex h-9 w-9 items-center justify-center rounded-lg bg-brand-50 text-brand-700 dark:bg-brand-950 dark:text-brand-300">
      <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        {children}
      </svg>
    </span>
  )
}

/** A static product preview with clearly labelled sample data (not real measurements). */
function SampleReport() {
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900" role="img" aria-label="Sample CodeForge report showing example metrics and findings">
      <div className="mb-3 flex items-center justify-between">
        <p className="text-sm font-semibold">acme/payments · PR #214</p>
        <span className="rounded bg-slate-100 px-2 py-0.5 text-xs text-slate-500 dark:bg-slate-800">Sample report</span>
      </div>
      <div className="grid grid-cols-2 gap-3">
        <div className="rounded-lg bg-slate-50 p-3 dark:bg-slate-800/60">
          <p className="text-xs text-slate-500">Test pass rate</p>
          <p className="text-xl font-semibold tabular-nums">97.4%</p>
          <svg viewBox="0 0 100 24" className="mt-1 h-6 w-full" aria-hidden="true">
            <polyline points="0,18 20,15 40,16 60,9 80,10 100,4" fill="none" className="stroke-brand-500" strokeWidth="2" />
          </svg>
        </div>
        <div className="rounded-lg bg-slate-50 p-3 dark:bg-slate-800/60">
          <p className="text-xs text-slate-500">Line coverage</p>
          <p className="text-xl font-semibold tabular-nums">81.2%</p>
          <div className="mt-2 h-1.5 rounded bg-slate-200 dark:bg-slate-700"><div className="h-1.5 w-[81%] rounded bg-brand-500" /></div>
        </div>
      </div>
      <ul className="mt-3 space-y-2 text-sm">
        <li className="flex items-start gap-2 rounded-lg border border-slate-200 p-2.5 dark:border-slate-800">
          <span className="rounded bg-red-100 px-1.5 py-0.5 text-xs font-medium text-red-800 dark:bg-red-950 dark:text-red-300">high</span>
          <span><span className="font-medium">SQL query built from an f-string</span><span className="block font-mono text-xs text-slate-500">billing/db.py:42 · PY-SQL-FORMAT</span></span>
        </li>
        <li className="flex items-start gap-2 rounded-lg border border-slate-200 p-2.5 dark:border-slate-800">
          <span className="rounded bg-amber-100 px-1.5 py-0.5 text-xs font-medium text-amber-800 dark:bg-amber-950 dark:text-amber-300">medium</span>
          <span><span className="font-medium">Cyclomatic complexity 14</span><span className="block font-mono text-xs text-slate-500">billing/refunds.py:88 · COMPLEXITY</span></span>
        </li>
      </ul>
      <div className="mt-3 flex flex-wrap gap-2 text-xs">
        <span className="rounded bg-brand-50 px-2 py-1 text-brand-800 dark:bg-brand-950 dark:text-brand-200">Regressions: 0 new failures</span>
        <span className="rounded bg-emerald-50 px-2 py-1 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300">3 tests fixed</span>
      </div>
    </div>
  )
}

export default function Landing() {
  const { user } = useAuth()
  const start = user ? '/app' : '/register'
  return (
    <div className="min-h-screen">
      <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/90 backdrop-blur dark:border-slate-800 dark:bg-slate-950/90">
        <div className="mx-auto flex h-14 max-w-6xl items-center justify-between px-4 sm:px-6">
          <Logo />
          <nav className="flex items-center gap-1 text-sm sm:gap-4">
            <a href="#features" className="hidden text-slate-600 hover:text-slate-900 sm:inline dark:text-slate-400 dark:hover:text-white">Features</a>
            <a href="#how" className="hidden text-slate-600 hover:text-slate-900 sm:inline dark:text-slate-400 dark:hover:text-white">How it works</a>
            <a href="/api/docs" className="hidden text-slate-600 hover:text-slate-900 md:inline dark:text-slate-400 dark:hover:text-white">API</a>
            {user ? (
              <Link to="/app" className="rounded-md bg-brand-700 px-3 py-1.5 font-medium text-white hover:bg-brand-600">Open dashboard</Link>
            ) : (
              <>
                <Link to="/login" className="rounded-md px-3 py-1.5 text-slate-700 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800">Sign in</Link>
                <Link to="/register" className="rounded-md bg-brand-700 px-3 py-1.5 font-medium text-white hover:bg-brand-600">Get started</Link>
              </>
            )}
          </nav>
        </div>
      </header>

      <main>
        <section className="mx-auto grid max-w-6xl items-center gap-10 px-4 py-14 sm:px-6 lg:grid-cols-2 lg:py-20">
          <div>
            <p className="inline-flex rounded-full bg-brand-50 px-3 py-1 text-xs font-medium text-brand-800 dark:bg-brand-950 dark:text-brand-200">Engineering quality platform</p>
            <h1 className="mt-4 text-4xl font-semibold tracking-tight sm:text-5xl">Quality you can measure.</h1>
            <p className="mt-4 max-w-xl text-lg text-slate-600 dark:text-slate-400">
              CodeForge reviews pull requests, detects test regressions and investigates failures in your GitHub repositories. Every metric shows its definition and sample size, and every finding points at the code behind it.
            </p>
            <div className="mt-7 flex flex-wrap gap-3">
              <Link to={start} className="rounded-md bg-brand-700 px-4 py-2.5 font-medium text-white hover:bg-brand-600">Connect a repository</Link>
              <a href="#how" className="rounded-md border border-slate-300 bg-white px-4 py-2.5 font-medium hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-900 dark:hover:bg-slate-800">See how it works</a>
            </div>
            <ul className="mt-7 flex flex-wrap gap-x-5 gap-y-2 text-sm text-slate-600 dark:text-slate-400">
              <li>✓ Works with public repositories, no setup</li>
              <li>✓ No AI guesses in findings</li>
              <li>✓ Code is never executed during analysis</li>
            </ul>
          </div>
          <SampleReport />
        </section>

        <section className="border-y border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900" aria-label="Supported formats">
          <dl className="mx-auto grid max-w-6xl grid-cols-2 gap-6 px-4 py-8 text-center sm:px-6 md:grid-cols-4">
            {[
              ['Languages parsed', 'Python · JS · TS · Go · Java'],
              ['Review rules', '30+'],
              ['Test reports', 'JUnit, Cobertura, JaCoCo, LCOV, Go'],
              ['Findings from AI', 'None'],
            ].map(([label, value]) => (
              <div key={label}>
                <dt className="text-xs text-slate-500">{label}</dt>
                <dd className="mt-1 font-semibold">{value}</dd>
              </div>
            ))}
          </dl>
        </section>

        <section id="features" className="mx-auto max-w-6xl scroll-mt-16 px-4 py-16 sm:px-6">
          <h2 className="text-2xl font-semibold tracking-tight">Everything a reviewer needs, in one place</h2>
          <p className="mt-2 max-w-2xl text-slate-600 dark:text-slate-400">Six connected modules answer the questions that come up before every merge.</p>
          <div className="mt-8 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {FEATURES.map((f) => (
              <article key={f.title} className="rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
                <Icon>{f.icon}</Icon>
                <h3 className="mt-3 font-semibold">{f.title}</h3>
                <p className="mt-1.5 text-sm text-slate-600 dark:text-slate-400">{f.body}</p>
              </article>
            ))}
          </div>
        </section>

        <section id="how" className="scroll-mt-16 border-t border-slate-200 bg-white py-16 dark:border-slate-800 dark:bg-slate-900">
          <div className="mx-auto max-w-6xl px-4 sm:px-6">
            <h2 className="text-2xl font-semibold tracking-tight">How it works</h2>
            <ol className="mt-8 grid gap-6 md:grid-cols-3">
              {STEPS.map((s) => (
                <li key={s.n} className="flex gap-4">
                  <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-brand-700 text-sm font-semibold text-white">{s.n}</span>
                  <div>
                    <h3 className="font-semibold">{s.title}</h3>
                    <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">{s.body}</p>
                  </div>
                </li>
              ))}
            </ol>
          </div>
        </section>

        <section className="mx-auto max-w-6xl px-4 py-16 sm:px-6">
          <div className="flex flex-col items-start justify-between gap-6 rounded-2xl bg-brand-800 px-8 py-10 text-white md:flex-row md:items-center">
            <div>
              <h2 className="text-2xl font-semibold tracking-tight">Review your next pull request with evidence</h2>
              <p className="mt-2 text-brand-100">Free to use. Connect a public repository in under a minute.</p>
            </div>
            <Link to={start} className="rounded-md bg-white px-5 py-2.5 font-medium text-brand-800 hover:bg-brand-50">Get started</Link>
          </div>
        </section>
      </main>

      <footer className="border-t border-slate-200 dark:border-slate-800">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-6 text-sm text-slate-500 sm:px-6">
          <Logo />
          <span>Engineering quality platform · <a href="/api/docs" className="hover:underline">API documentation</a></span>
        </div>
      </footer>
    </div>
  )
}
