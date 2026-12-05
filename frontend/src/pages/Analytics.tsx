import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { RepoPicker } from '../components/RepoPicker'
import { Badge, Card, ErrorState, Input, Loading, PageHeader } from '../components/ui'
import { api } from '../services/api'
import type { Analytics as AnalyticsData, Metric } from '../types/api'

function Sparkline({ points }: { points: number[] }) {
  if (points.length < 2) return null
  const w = 220
  const h = 44
  const min = Math.min(...points)
  const max = Math.max(...points)
  const span = max - min || 1
  const d = points.map((p, i) => `${i === 0 ? 'M' : 'L'}${(i / (points.length - 1)) * w},${h - 4 - ((p - min) / span) * (h - 8)}`).join(' ')
  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="mt-2 h-11 w-full" role="img" aria-label={`Trend from ${points[0]} to ${points[points.length - 1]}`}>
      <path d={d} fill="none" strokeWidth="2" className="stroke-brand-500" />
    </svg>
  )
}

function MetricCard({ m }: { m: Metric }) {
  const values = m.series.map((p) => (typeof p.v === 'number' ? p.v : typeof p.created === 'number' ? (p.created as number) : NaN)).filter((v) => !Number.isNaN(v))
  return (
    <Card title={m.label} actions={m.status === 'ok' ? <span className="text-xs text-slate-500">n = {m.sample_size}</span> : <Badge tone="amber">insufficient data</Badge>}>
      {m.value !== null ? (
        <p className="text-3xl font-semibold tabular-nums">{m.value}<span className="ml-1 text-base font-normal text-slate-500">{m.unit}</span></p>
      ) : (
        <p className="text-sm text-slate-500">{m.reason}</p>
      )}
      <Sparkline points={values} />
      <details className="mt-2 text-xs text-slate-500">
        <summary className="cursor-pointer">How this is calculated</summary>
        <p className="mt-1">{m.definition}</p>
      </details>
    </Card>
  )
}

const iso = (d: Date) => d.toISOString().slice(0, 10)

export default function Analytics() {
  const [repo, setRepo] = useState<number | null>(null)
  const [since, setSince] = useState(() => iso(new Date(Date.now() - 90 * 86400_000)))
  const [until, setUntil] = useState(() => iso(new Date()))
  const q = useQuery({
    queryKey: ['analytics', repo, since, until],
    queryFn: () => api.get<AnalyticsData>('/api/analytics', { repository_id: repo, since: `${since}T00:00:00Z`, until: `${until}T23:59:59Z` }),
  })
  return (
    <>
      <PageHeader
        title="Engineering analytics"
        subtitle="Each metric is shown on its own with its definition and sample size. Missing data is shown as missing; there is no blended quality score."
        actions={<>
          <RepoPicker allowAll value={repo} onChange={setRepo} />
          <Input type="date" aria-label="From date" value={since} onChange={(e) => setSince(e.target.value)} className="w-auto" />
          <Input type="date" aria-label="To date" value={until} onChange={(e) => setUntil(e.target.value)} className="w-auto" />
        </>}
      />
      {q.isLoading ? <Loading /> : q.error || !q.data ? <ErrorState error={q.error} onRetry={q.refetch} /> : (
        <>
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">{q.data.metrics.map((m) => <MetricCard key={m.key} m={m} />)}</div>
          <Card className="mt-6" title="Findings by category (reviews in range)">
            {Object.keys(q.data.breakdowns.findings_by_category).length === 0 ? <p className="text-sm text-slate-500">No review findings in this range.</p> : (
              <ul className="space-y-1.5">
                {Object.entries(q.data.breakdowns.findings_by_category).sort((a, b) => b[1] - a[1]).map(([cat, n]) => {
                  const max = Math.max(...Object.values(q.data.breakdowns.findings_by_category))
                  return (
                    <li key={cat} className="flex items-center gap-2 text-sm">
                      <span className="w-32">{cat}</span>
                      <span className="h-2 rounded bg-brand-500" style={{ width: `${(n / max) * 60}%` }} />
                      <span className="tabular-nums text-slate-500">{n}</span>
                    </li>
                  )
                })}
              </ul>
            )}
          </Card>
        </>
      )}
    </>
  )
}
