import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { FormEvent } from 'react'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { CiTokens } from '../components/CiTokens'
import { DeploymentsCard } from '../components/RepoAutomation'
import { NoRepositories, RepoPicker, useRepositories } from '../components/RepoPicker'
import { useAuth } from '../hooks/useAuth'
import { Badge, Button, Card, EmptyState, ErrorState, Field, InlineError, Input, Loading, Mono, PageHeader, Select, ShowMore, StatusBadge } from '../components/ui'
import { usePagedList } from '../hooks/usePagedList'
import { api } from '../services/api'
import type { Pull, Regression, TestRun } from '../types/api'
import { pct, shortSha, timeAgo } from '../utils/format'

function UploadForm({ repoId, pulls }: { repoId: number; pulls: Pull[] }) {
  const qc = useQueryClient()
  const [ref, setRef] = useState('')
  const [sha, setSha] = useState('')
  const [pr, setPr] = useState('')
  const [junit, setJunit] = useState<File | null>(null)
  const [coverage, setCoverage] = useState<File | null>(null)
  const upload = useMutation({
    mutationFn: () => {
      const fd = new FormData()
      fd.append('junit', junit!)
      if (coverage) fd.append('coverage', coverage)
      fd.append('ref', ref)
      if (sha) fd.append('commit_sha', sha)
      if (pr) fd.append('pull_request_id', pr)
      return api.post<TestRun>(`/api/repositories/${repoId}/test-runs/upload`, fd)
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['runs', repoId] }); setJunit(null); setCoverage(null) },
  })
  return (
    <form className="space-y-3" onSubmit={(e: FormEvent) => { e.preventDefault(); upload.mutate() }}>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Branch / ref">{(id) => <Input id={id} required placeholder="main" value={ref} onChange={(e) => setRef(e.target.value)} />}</Field>
        <Field label="Commit SHA (optional)">{(id) => <Input id={id} pattern="[0-9a-fA-F]{7,64}" className="font-mono" value={sha} onChange={(e) => setSha(e.target.value.trim())} />}</Field>
      </div>
      <Field label="Pull request (optional)">{(id) => <Select id={id} value={pr} onChange={(e) => setPr(e.target.value)}><option value="">None</option>{pulls.map((p) => <option key={p.id} value={p.id}>#{p.number} {p.title}</option>)}</Select>}</Field>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="JUnit XML report" hint="pytest --junitxml, jest-junit, vitest --reporter=junit, Maven Surefire…">{(id) => <input id={id} type="file" required accept=".xml,application/xml,text/xml" onChange={(e) => setJunit(e.target.files?.[0] ?? null)} className="text-sm" />}</Field>
        <Field label="Coverage report (optional)" hint="Cobertura XML, JaCoCo XML, LCOV or a Go cover profile">{(id) => <input id={id} type="file" accept=".xml,.info,.lcov,.out,.txt,text/plain,application/xml" onChange={(e) => setCoverage(e.target.files?.[0] ?? null)} className="text-sm" />}</Field>
      </div>
      <InlineError error={upload.error} />
      <Button type="submit" loading={upload.isPending} disabled={!junit}>Upload results</Button>
    </form>
  )
}

export default function Testing() {
  const { repoId } = useParams()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const repos = useRepositories()
  const [picked, setPicked] = useState<number | null>(null)
  const repo = repoId ? Number(repoId) : picked ?? repos.data?.[0]?.id ?? null
  const { user } = useAuth()
  const orgId = repos.data?.find((r) => r.id === repo)?.organization_id
  const isAdmin = ['owner', 'admin'].includes(user?.organizations.find((o) => o.id === orgId)?.role ?? '')
  const [base, setBase] = useState<number | null>(null)
  const [head, setHead] = useState<number | null>(null)
  const [sandboxRef, setSandboxRef] = useState('')
  const caps = useQuery({ queryKey: ['testing-caps'], queryFn: () => api.get<{ sandbox: boolean }>('/api/testing/capabilities') })
  const runs = usePagedList<TestRun>(['runs', repo, 'paged'], `/api/repositories/${repo}/test-runs`, { enabled: !!repo, refetchInterval: (items) => (items.some((r) => ['queued', 'running'].includes(r.status)) ? 3000 : false) })
  const pulls = useQuery({ queryKey: ['pulls', repo], queryFn: () => api.get<Pull[]>(`/api/repositories/${repo}/pulls`), enabled: !!repo })
  const regressions = useQuery({ queryKey: ['regressions', repo], queryFn: () => api.get<Regression[]>(`/api/repositories/${repo}/regressions`), enabled: !!repo })
  const compare = useMutation({ mutationFn: () => api.post<Regression>(`/api/repositories/${repo}/regressions`, { base_run_id: base, head_run_id: head }), onSuccess: (r) => navigate(`/app/regressions/${r.id}`) })
  const sandbox = useMutation({ mutationFn: () => api.post(`/api/repositories/${repo}/test-runs`, { ref: sandboxRef }), onSuccess: () => qc.invalidateQueries({ queryKey: ['runs', repo] }) })

  if (repos.isLoading) return <Loading />
  if (!repos.data?.length) return <><PageHeader title="Testing" /><NoRepositories /></>
  return (
    <>
      <PageHeader title="Testing & regressions" subtitle="Record test results, compare a baseline with a change, and find newly introduced failures." actions={!repoId && <RepoPicker value={repo} onChange={setPicked} />} />
      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="Add results from CI">{repo && <UploadForm repoId={repo} pulls={pulls.data ?? []} />}</Card>
        {repo && isAdmin && <CiTokens repoId={repo} />}
        <Card title="Run tests in the sandbox" actions={caps.data && <Badge tone={caps.data.sandbox ? 'green' : 'gray'}>{caps.data.sandbox ? 'available' : 'not enabled'}</Badge>}>
          {caps.data?.sandbox ? (
            <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); sandbox.mutate() }}>
              <p className="text-sm text-slate-500">The ref is downloaded and tested in an isolated container: dependency install with network, tests without network, CPU/memory/time limits, no credentials.</p>
              <Field label="Branch / tag / commit">{(id) => <Input id={id} required value={sandboxRef} onChange={(e) => setSandboxRef(e.target.value)} />}</Field>
              <InlineError error={sandbox.error} />
              <Button type="submit" loading={sandbox.isPending}>Start run</Button>
            </form>
          ) : (
            <div className="space-y-2 text-sm text-slate-600 dark:text-slate-400">
              <p>This deployment does not have an isolated container runtime, so CodeForge will not execute repository code here. Repository code is never run on the application server.</p>
              <p>Generate a JUnit report in your CI and upload it, for example <Mono>pytest --junitxml=junit.xml --cov --cov-report=xml</Mono>. See the documentation for a GitHub Actions step that uploads results automatically.</p>
            </div>
          )}
        </Card>
      </div>

      <Card className="mt-6" title="Test runs" actions={<Button disabled={!base || !head || base === head} loading={compare.isPending} onClick={() => compare.mutate()}>Compare baseline → change</Button>}>
        <InlineError error={compare.error} />
        {runs.isLoading ? <Loading /> : runs.error ? <ErrorState error={runs.error} /> : !runs.data?.length ? <EmptyState title="No test runs yet" description="Upload a JUnit report to record the first run." /> : (
          <div className="overflow-x-auto">
            <p className="mb-2 text-xs text-slate-500">Pick a baseline (B) and a change (C) run to generate a regression report.</p>
            <table className="w-full text-sm">
              <thead className="text-left text-xs text-slate-500"><tr><th className="py-1">B</th><th>C</th><th>Run</th><th>Ref</th><th>Status</th><th>Passed</th><th>Failed</th><th>Skipped</th><th>Pass rate</th><th>Coverage</th><th>When</th></tr></thead>
              <tbody>
                {runs.data.map((r) => (
                  <tr key={r.id} className="border-t border-slate-100 dark:border-slate-800">
                    <td><input type="radio" name="base" aria-label={`Baseline run ${r.id}`} checked={base === r.id} onChange={() => setBase(r.id)} /></td>
                    <td><input type="radio" name="head" aria-label={`Change run ${r.id}`} checked={head === r.id} onChange={() => setHead(r.id)} /></td>
                    <td className="py-1.5"><Link className="hover:underline" to={`/app/test-runs/${r.id}`}>#{r.id}</Link> <Badge>{r.source}</Badge></td>
                    <td><Mono>{r.ref}</Mono> <span className="font-mono text-xs text-slate-500">{shortSha(r.commit_sha)}</span></td>
                    <td><StatusBadge status={r.status} /></td>
                    <td className="tabular-nums">{r.passed}</td>
                    <td className="tabular-nums text-red-600">{r.failed + r.errors || ''}</td>
                    <td className="tabular-nums text-slate-500">{r.skipped || ''}</td>
                    <td className="tabular-nums">{r.status === 'completed' ? pct(r.passed, r.total - r.skipped) : '—'}</td>
                    <td className="tabular-nums">{r.coverage_percent !== null ? `${r.coverage_percent}%` : '—'}</td>
                    <td className="text-xs text-slate-500">{timeAgo(r.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {runs.data && <ShowMore shown={runs.data.length} total={runs.total} hasMore={!!runs.hasNextPage} loading={runs.isFetchingNextPage} onClick={() => runs.fetchNextPage()} />}
      </Card>
      <Card className="mt-6" title="Regression reports">
        {!regressions.data?.length ? <p className="text-sm text-slate-500">No comparisons yet.</p> : (
          <ul className="space-y-1.5 text-sm">
            {regressions.data.map((r) => <li key={r.id}><Link className="hover:underline" to={`/app/regressions/${r.id}`}>Report #{r.id}: run #{r.base_run_id} → #{r.head_run_id}</Link> <StatusBadge status={r.verdict} /> <span className="text-slate-500">{r.newly_failing.length} newly failing · {timeAgo(r.created_at)}</span></li>)}
          </ul>
        )}
      </Card>
      {repo && <DeploymentsCard repoId={repo} canEdit={['owner', 'admin', 'member'].includes(user?.organizations.find((o) => o.id === orgId)?.role ?? '')} />}
    </>
  )
}
