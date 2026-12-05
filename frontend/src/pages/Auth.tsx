import { useQueryClient } from '@tanstack/react-query'
import type { FormEvent } from 'react'
import { useState } from 'react'
import { Link, Navigate, useNavigate, useSearchParams } from 'react-router-dom'
import { Button, Field, InlineError, Input } from '../components/ui'
import { useAuth } from '../hooks/useAuth'
import { Logo } from '../layouts/AppLayout'
import { api, githubLoginUrl } from '../services/api'
import type { User } from '../types/api'
import { safeNext } from '../utils/format'

const OAUTH_ERRORS: Record<string, string> = {
  oauth_state: 'The GitHub sign-in could not be verified. Please try again.',
  oauth_failed: 'GitHub sign-in failed. Please try again.',
  email_exists_link_from_settings: 'An account with your GitHub email already exists. Sign in with your password, then connect GitHub from Settings.',
}


function AuthShell({ title, children, footer }: { title: string; children: React.ReactNode; footer: React.ReactNode }) {
  return (
    <div className="grid min-h-screen lg:grid-cols-2">
      <aside className="hidden flex-col justify-between bg-brand-800 p-10 text-white lg:flex">
        <span className="text-lg font-semibold">CodeForge</span>
        <div>
          <p className="text-3xl font-semibold tracking-tight">Quality you can measure.</p>
          <ul className="mt-6 space-y-3 text-brand-100">
            <li>✓ Pull request review with 30+ deterministic rules</li>
            <li>✓ Regression reports from your CI test results</li>
            <li>✓ Metrics shown with definitions and sample sizes</li>
          </ul>
        </div>
        <p className="text-sm text-brand-200">Findings come from rules and analyzers, never from AI guesses.</p>
      </aside>
      <div className="flex flex-col items-center justify-center px-4 py-10">
        <div className="mb-6"><Logo /></div>
        <div className="w-full max-w-sm rounded-xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <h1 className="mb-4 text-lg font-semibold">{title}</h1>
          {children}
        </div>
        <p className="mt-4 text-sm text-slate-500">{footer}</p>
      </div>
    </div>
  )
}

function GitHubButton() {
  return (
    <a href={githubLoginUrl} className="flex w-full items-center justify-center gap-2 rounded-md border border-slate-300 px-3 py-1.5 text-sm font-medium hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800">
      <svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z" /></svg>
      Continue with GitHub
    </a>
  )
}

export function LoginPage() {
  const { user } = useAuth()
  const qc = useQueryClient()
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<unknown>(params.get('error') ? new Error(OAUTH_ERRORS[params.get('error')!] ?? 'Sign-in failed.') : null)
  const [busy, setBusy] = useState(false)
  if (user) return <Navigate to={safeNext(params.get('next'))} replace />

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const me = await api.post<User>('/api/auth/login', { email, password })
      qc.setQueryData(['me'], me)
      navigate(safeNext(params.get('next')))
    } catch (err) {
      setError(err)
    } finally {
      setBusy(false)
    }
  }
  return (
    <AuthShell title="Sign in to CodeForge" footer={<>No account? <Link className="text-brand-600 hover:underline" to="/register">Create one</Link></>}>
      <form onSubmit={submit} className="space-y-4">
        <Field label="Email">{(id) => <Input id={id} type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />}</Field>
        <Field label="Password">{(id) => <Input id={id} type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />}</Field>
        <InlineError error={error} />
        <Button type="submit" loading={busy} className="w-full">Sign in</Button>
      </form>
      <div className="my-4 text-center text-xs text-slate-500">or</div>
      <GitHubButton />
    </AuthShell>
  )
}

export function RegisterPage() {
  const { user } = useAuth()
  const qc = useQueryClient()
  const navigate = useNavigate()
  const [form, setForm] = useState({ display_name: '', email: '', password: '' })
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  if (user) return <Navigate to="/app" replace />

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const me = await api.post<User>('/api/auth/register', form)
      qc.setQueryData(['me'], me)
      navigate('/app')
    } catch (err) {
      setError(err)
    } finally {
      setBusy(false)
    }
  }
  return (
    <AuthShell title="Create your account" footer={<>Already registered? <Link className="text-brand-600 hover:underline" to="/login">Sign in</Link></>}>
      <form onSubmit={submit} className="space-y-4">
        <Field label="Name">{(id) => <Input id={id} required maxLength={120} autoComplete="name" value={form.display_name} onChange={(e) => setForm({ ...form, display_name: e.target.value })} />}</Field>
        <Field label="Email">{(id) => <Input id={id} type="email" required autoComplete="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />}</Field>
        <Field label="Password" hint="At least 10 characters.">{(id) => <Input id={id} type="password" required minLength={10} autoComplete="new-password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} />}</Field>
        <InlineError error={error} />
        <Button type="submit" loading={busy} className="w-full">Create account</Button>
      </form>
      <div className="my-4 text-center text-xs text-slate-500">or</div>
      <GitHubButton />
    </AuthShell>
  )
}
