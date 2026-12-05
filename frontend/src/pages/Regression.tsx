import { useMutation, useQuery } from '@tanstack/react-query'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { Button, Card, ErrorState, InlineError, Loading, Mono, PageHeader, Stat, StatusBadge } from '../components/ui'
import { api } from '../services/api'
import type { Investigation, Regression } from '../types/api'
import { timeAgo } from '../utils/format'

const VERDICT_TEXT = {
  regressions_found: 'Tests that passed in the baseline now fail.',
  no_regressions_detected: 'No baseline-passing test fails in the change. This covers only behavior the tests exercise.',
  inconclusive: 'The comparison cannot support a conclusion (see notes).',
}

export default function RegressionPage() {
  const { reportId } = useParams()
  const navigate = useNavigate()
  const report = useQuery({ queryKey: ['regression', reportId], queryFn: () => api.get<Regression>(`/api/regressions/${reportId}`) })
  const investigate = useMutation({ mutationFn: () => api.post<Investigation>('/api/investigations', { regression_report_id: Number(reportId) }), onSuccess: (inv) => navigate(`/app/investigations/${inv.id}`) })
  if (report.isLoading) return <Loading />
  if (report.error || !report.data) return <ErrorState error={report.error} onRetry={report.refetch} />
  const r = report.data
  return (
    <>
      <PageHeader
        crumbs={[{ label: 'Testing', to: `/app/repositories/${r.repository_id}/testing` }, { label: `Regression report #${r.id}` }]}
        title={`Regression report #${r.id}`}
        subtitle={<>Baseline <Link className="text-brand-600 hover:underline" to={`/app/test-runs/${r.base_run_id}`}>run #{r.base_run_id}</Link> → change <Link className="text-brand-600 hover:underline" to={`/app/test-runs/${r.head_run_id}`}>run #{r.head_run_id}</Link>{r.pull_request_id && <> · <Link className="text-brand-600 hover:underline" to={`/app/pulls/${r.pull_request_id}`}>pull request</Link></>} · {timeAgo(r.created_at)}</>}
        actions={r.newly_failing.length > 0 && <Button loading={investigate.isPending} onClick={() => investigate.mutate()}>Investigate new failures</Button>}
      />
      <InlineError error={investigate.error} />
      <div className="mb-4 rounded-lg border border-slate-200 p-4 dark:border-slate-800"><StatusBadge status={r.verdict} /> <span className="ml-2 text-sm">{VERDICT_TEXT[r.verdict]}</span></div>
      <div className="mb-6 grid grid-cols-2 gap-3 md:grid-cols-5">
        <Stat label="Newly failing" value={r.newly_failing.length} />
        <Stat label="Pre-existing failures" value={r.still_failing.length} />
        <Stat label="Fixed" value={r.fixed.length} />
        <Stat label="Added tests" value={r.added_tests.length} />
        <Stat label="Removed tests" value={r.removed_tests.length} />
      </div>
      {r.notes.length > 0 && <Card className="mb-6" title="Notes"><ul className="list-disc space-y-1 pl-5 text-sm">{r.notes.map((n) => <li key={n}>{n}</li>)}</ul></Card>}
      <Card className="mb-6" title="Newly failing tests">
        {r.newly_failing.length === 0 ? <p className="text-sm text-slate-500">None.</p> : (
          <ul className="space-y-3">
            {r.newly_failing.map((f) => (
              <li key={f.test_id} className="text-sm">
                <p><StatusBadge status={f.status} /> <Mono>{f.test_id}</Mono> <span className="text-xs text-slate-500">baseline: {f.base_status ?? 'did not exist'}{f.note ? ` (${f.note})` : ''}</span></p>
                {f.message && <p className="mt-0.5 text-red-700 dark:text-red-400">{f.message}</p>}
                {r.related_changes[f.test_id] && (
                  <ul className="mt-1 ml-4 list-disc text-xs text-slate-600 dark:text-slate-400">
                    {r.related_changes[f.test_id].map((c) => <li key={c.path}>Possibly related change: <Mono>{c.path}</Mono> ({c.reasons.join('; ')})</li>)}
                  </ul>
                )}
              </li>
            ))}
          </ul>
        )}
      </Card>
      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="Pre-existing failures (also failing in baseline)">{r.still_failing.length ? <ul className="space-y-1 text-sm">{r.still_failing.map((f) => <li key={f.test_id}><Mono>{f.test_id}</Mono></li>)}</ul> : <p className="text-sm text-slate-500">None.</p>}</Card>
        <Card title="Fixed by the change">{r.fixed.length ? <ul className="space-y-1 text-sm">{r.fixed.map((f) => <li key={f.test_id}><Mono>{f.test_id}</Mono></li>)}</ul> : <p className="text-sm text-slate-500">None.</p>}</Card>
        <Card title="Added tests">{r.added_tests.length ? <ul className="space-y-1 text-sm">{r.added_tests.map((t) => <li key={t}><Mono>{t}</Mono></li>)}</ul> : <p className="text-sm text-slate-500">None.</p>}</Card>
        <Card title="Removed tests">{r.removed_tests.length ? <ul className="space-y-1 text-sm">{r.removed_tests.map((t) => <li key={t}><Mono>{t}</Mono></li>)}</ul> : <p className="text-sm text-slate-500">None.</p>}</Card>
      </div>
    </>
  )
}
