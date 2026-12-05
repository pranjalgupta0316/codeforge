import { useMutation, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { Badge, Button, Card, ErrorState, InlineError, Input, Loading, Mono, PageHeader, Stat, StatusBadge } from '../components/ui'
import { api } from '../services/api'
import type { Investigation, TestRunDetail } from '../types/api'
import { pct, shortSha, timeAgo } from '../utils/format'

export default function TestRunPage() {
  const { runId } = useParams()
  const navigate = useNavigate()
  const [filter, setFilter] = useState('')
  const [onlyFailing, setOnlyFailing] = useState(true)
  const [open, setOpen] = useState<number | null>(null)
  const run = useQuery({ queryKey: ['run', runId], queryFn: () => api.get<TestRunDetail>(`/api/test-runs/${runId}`), refetchInterval: (q) => (q.state.data && ['queued', 'running'].includes(q.state.data.status) ? 3000 : false) })
  const investigate = useMutation({ mutationFn: () => api.post<Investigation>('/api/investigations', { test_run_id: Number(runId) }), onSuccess: (inv) => navigate(`/app/investigations/${inv.id}`) })
  if (run.isLoading) return <Loading />
  if (run.error || !run.data) return <ErrorState error={run.error} onRetry={run.refetch} />
  const r = run.data
  const failing = r.failed + r.errors
  const cases = r.cases.filter((c) => (!onlyFailing || c.status === 'failed' || c.status === 'error') && (!filter || c.test_id.toLowerCase().includes(filter.toLowerCase())))
  return (
    <>
      <PageHeader
        crumbs={[{ label: 'Testing', to: `/app/repositories/${r.repository_id}/testing` }, { label: `Run #${r.id}` }]}
        title={`Test run #${r.id}`}
        subtitle={<><Mono>{r.ref}</Mono> at <Mono>{shortSha(r.commit_sha)}</Mono> · {r.source === 'upload' ? 'uploaded report' : 'sandbox execution'} · {timeAgo(r.created_at)}</>}
        actions={failing > 0 && <Button loading={investigate.isPending} onClick={() => investigate.mutate()}>Investigate failures</Button>}
      />
      <InlineError error={investigate.error} />
      <div className="mb-6 grid grid-cols-2 gap-3 md:grid-cols-6">
        <Stat label="Status" value={<StatusBadge status={r.status} />} />
        <Stat label="Total" value={r.total} />
        <Stat label="Passed" value={r.passed} />
        <Stat label="Failed + errors" value={failing} />
        <Stat label="Pass rate" value={r.status === 'completed' ? pct(r.passed, r.total - r.skipped) : '—'} hint="excludes skipped" />
        <Stat label="Coverage" value={r.coverage_percent !== null ? `${r.coverage_percent}%` : '—'} hint={r.coverage_percent === null ? 'no coverage report' : undefined} />
      </div>
      {r.error_message && <p role="alert" className="mb-4 rounded-md bg-red-50 p-3 text-sm text-red-800 dark:bg-red-950/40 dark:text-red-300">{r.error_message}</p>}
      <Card title="Test cases" actions={<><label className="flex items-center gap-1 text-xs"><input type="checkbox" checked={onlyFailing} onChange={(e) => setOnlyFailing(e.target.checked)} /> failing only</label><Input aria-label="Filter tests" placeholder="Filter…" className="w-48" value={filter} onChange={(e) => setFilter(e.target.value)} /></>}>
        {cases.length === 0 ? <p className="text-sm text-slate-500">{onlyFailing ? 'No failing tests.' : 'No tests match.'}</p> : (
          <ul className="divide-y divide-slate-100 dark:divide-slate-800">
            {cases.map((c) => (
              <li key={c.id} className="py-1.5">
                <button className="flex w-full items-center gap-2 text-left text-sm" aria-expanded={open === c.id} onClick={() => setOpen(open === c.id ? null : c.id)}>
                  <StatusBadge status={c.status} />
                  <span className="truncate font-mono text-xs">{c.test_id}</span>
                  <span className="ml-auto text-xs text-slate-500">{c.duration_seconds !== null ? `${c.duration_seconds.toFixed(3)}s` : ''}</span>
                </button>
                {open === c.id && (c.message || c.details) && (
                  <div className="mt-2 space-y-1">
                    {c.message && <p className="text-sm text-red-700 dark:text-red-400">{c.message}</p>}
                    {c.details && <pre className="max-h-80 overflow-auto rounded bg-slate-100 p-2 font-mono text-xs dark:bg-slate-800">{c.details}</pre>}
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </Card>
      <div className="mt-6 grid gap-6 lg:grid-cols-2">
        <Card title="Execution environment">
          {Object.keys(r.environment).length === 0 ? <p className="text-sm text-slate-500">No environment metadata.</p> : (
            <dl className="space-y-1 text-sm">{Object.entries(r.environment).map(([k, v]) => <div key={k} className="flex gap-2"><dt className="w-36 shrink-0 text-slate-500">{k}</dt><dd className="font-mono text-xs break-all">{String(v)}</dd></div>)}</dl>
          )}
          {r.framework && <p className="mt-2 text-sm">Framework: <Badge>{r.framework}</Badge></p>}
        </Card>
        <Card title="Execution log">{r.log ? <pre className="max-h-96 overflow-auto rounded bg-slate-950 p-3 font-mono text-xs text-slate-200">{r.log}</pre> : <p className="text-sm text-slate-500">No log captured (uploaded reports contain results only).</p>}</Card>
      </div>
    </>
  )
}
