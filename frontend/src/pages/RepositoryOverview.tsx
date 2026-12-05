import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { Badge, Button, Card, EmptyState, ErrorState, InlineError, Input, Loading, Mono, PageHeader, SeverityBadge, Stat, StatusBadge } from '../components/ui'
import { api } from '../services/api'
import type { Repository, Snapshot, SnapshotBrief, Summary } from '../types/api'
import { formatNumber, shortSha, timeAgo } from '../utils/format'

const LANG_COLORS = ['#6366f1', '#10b981', '#f59e0b', '#ef4444', '#0ea5e9', '#a855f7', '#64748b']

function LanguageBar({ languages }: { languages: Summary['languages'] }) {
  if (!languages.length) return <p className="text-sm text-slate-500">No source code in a recognized language.</p>
  return (
    <div>
      <div className="flex h-2.5 overflow-hidden rounded-full" role="img" aria-label="Language distribution">
        {languages.map((l, i) => <div key={l.language} style={{ width: `${l.percent}%`, background: LANG_COLORS[i % LANG_COLORS.length] }} />)}
      </div>
      <ul className="mt-3 grid grid-cols-2 gap-1 text-sm sm:grid-cols-3">
        {languages.slice(0, 9).map((l, i) => (
          <li key={l.language} className="flex items-center gap-2">
            <span className="h-2.5 w-2.5 rounded-full" style={{ background: LANG_COLORS[i % LANG_COLORS.length] }} />
            {l.language} <span className="text-slate-500">{l.percent}% · {l.files} files</span>
          </li>
        ))}
      </ul>
    </div>
  )
}

function DependencyGraph({ graph }: { graph: Summary['dependency_graph'] }) {
  const nodes = graph.nodes.filter((n) => graph.edges.some((e) => e.source === n.id || e.target === n.id)).slice(0, 18)
  if (nodes.length < 2) return <p className="text-sm text-slate-500">Not enough cross-directory imports to draw a graph.</p>
  const size = 420
  const r = 150
  const pos = new Map(nodes.map((n, i) => [n.id, { x: size / 2 + r * Math.cos((2 * Math.PI * i) / nodes.length - Math.PI / 2), y: size / 2 + r * Math.sin((2 * Math.PI * i) / nodes.length - Math.PI / 2) }]))
  const maxW = Math.max(...graph.edges.map((e) => e.weight), 1)
  return (
    <div className="grid gap-4 lg:grid-cols-[auto_1fr]">
      <svg viewBox={`0 0 ${size} ${size}`} className="mx-auto w-full max-w-md" role="img" aria-label="Directory dependency graph">
        <defs>
          <marker id="arrow" viewBox="0 0 10 10" refX="16" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
            <path d="M 0 0 L 10 5 L 0 10 z" className="fill-slate-400" />
          </marker>
        </defs>
        {graph.edges.filter((e) => pos.has(e.source) && pos.has(e.target)).map((e) => {
          const a = pos.get(e.source)!
          const b = pos.get(e.target)!
          return <line key={`${e.source}-${e.target}`} x1={a.x} y1={a.y} x2={b.x} y2={b.y} strokeWidth={0.6 + (2.4 * e.weight) / maxW} className="stroke-slate-400/60" markerEnd="url(#arrow)" />
        })}
        {nodes.map((n) => {
          const p = pos.get(n.id)!
          return (
            <g key={n.id}>
              <circle cx={p.x} cy={p.y} r={7} className="fill-brand-500" />
              <text x={p.x} y={p.y - 11} textAnchor="middle" className="fill-slate-700 text-[10px] dark:fill-slate-300">{n.id.length > 22 ? '…' + n.id.slice(-21) : n.id}</text>
            </g>
          )
        })}
      </svg>
      <div>
        <p className="mb-2 text-xs text-slate-500">Strongest dependencies (number of file-level imports)</p>
        <ul className="space-y-1 text-sm">
          {graph.edges.slice(0, 12).map((e) => <li key={`${e.source}-${e.target}`}><Mono>{e.source}</Mono> → <Mono>{e.target}</Mono> <span className="text-slate-500">×{e.weight}</span></li>)}
        </ul>
      </div>
    </div>
  )
}

function SummaryView({ repo, snapshot }: { repo: Repository; snapshot: Snapshot }) {
  const s = snapshot.summary
  const stats = s.stats
  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 lg:grid-cols-6">
        <Stat label="Files" value={formatNumber(stats.total_files as number)} hint={`${stats.skipped_files} skipped (vendored/large)`} />
        <Stat label="Lines of code" value={formatNumber(stats.code_lines as number)} />
        <Stat label="Source / test files" value={`${stats.source_files} / ${stats.test_files}`} />
        <Stat label="Classes" value={formatNumber(stats.classes as number)} />
        <Stat label="Functions + methods" value={formatNumber((stats.functions as number) + (stats.methods as number))} />
        <Stat label="Internal imports" value={formatNumber(stats.internal_import_edges as number)} />
      </div>
      {stats.truncated && <p className="rounded-md bg-amber-50 p-3 text-sm text-amber-800 dark:bg-amber-950/40 dark:text-amber-300">The repository exceeded analysis limits; results cover a subset of files.</p>}
      <Card title="Architecture summary" actions={<Badge tone="green" title="Derived from parsed code and manifests, no AI">static analysis</Badge>}>
        <div className="space-y-3 text-sm leading-relaxed">{s.architecture.split('\n\n').map((p, i) => <p key={i}>{p.split('`').map((part, j) => (j % 2 ? <Mono key={j}>{part}</Mono> : part))}</p>)}</div>
      </Card>
      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="Technology stack">
          <LanguageBar languages={s.languages} />
          <div className="mt-4 flex flex-wrap gap-1.5">
            {s.frameworks.length ? s.frameworks.map((f) => <Badge key={f.name} tone="violet" title={f.evidence}>{f.name}</Badge>) : <span className="text-sm text-slate-500">No frameworks detected in manifests.</span>}
          </div>
        </Card>
        <Card title="Entry points">
          {s.entry_points.length ? (
            <ul className="space-y-1.5 text-sm">
              {s.entry_points.map((e) => (
                <li key={e.path}>
                  {e.path.includes('#') ? <Mono>{e.path}</Mono> : <Link to={`/app/repositories/${repo.id}/explorer?path=${encodeURIComponent(e.path)}`}><Mono className="hover:underline">{e.path}</Mono></Link>}
                  <span className="ml-2 text-slate-500">{e.reason}</span>
                </li>
              ))}
            </ul>
          ) : <p className="text-sm text-slate-500">No entry points detected.</p>}
        </Card>
      </div>
      <Card title="Potential concerns">
        {s.concerns.length === 0 ? <p className="text-sm text-slate-500">No concerns detected by the structural checks.</p> : (
          <ul className="space-y-4">
            {s.concerns.map((c) => (
              <li key={c.kind}>
                <div className="flex items-center gap-2"><SeverityBadge severity={c.severity} /><span className="font-medium">{c.title}</span></div>
                <p className="mt-1 text-sm text-slate-500">{c.detail}</p>
                <ul className="mt-1 space-y-0.5 font-mono text-xs text-slate-600 dark:text-slate-400">{c.evidence.map((e) => <li key={e}>{e}</li>)}</ul>
              </li>
            ))}
          </ul>
        )}
      </Card>
      <Card title="Important modules" actions={<span className="text-xs text-slate-500">ranked by how many modules import them and their size</span>}>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-left text-xs text-slate-500"><tr><th className="py-1 pr-3">Module</th><th className="pr-3">Imported by</th><th className="pr-3">Imports</th><th className="pr-3">Symbols</th><th>Key symbols</th></tr></thead>
            <tbody>
              {s.important_modules.map((m) => (
                <tr key={m.path} className="border-t border-slate-100 dark:border-slate-800">
                  <td className="py-1.5 pr-3"><Link to={`/app/repositories/${repo.id}/explorer?path=${encodeURIComponent(m.path)}`} className="font-mono text-xs hover:underline">{m.path}</Link></td>
                  <td className="pr-3 tabular-nums">{m.fan_in}</td>
                  <td className="pr-3 tabular-nums">{m.fan_out}</td>
                  <td className="pr-3 tabular-nums">{m.symbols}</td>
                  <td className="truncate text-xs text-slate-500">{m.top_symbols.join(', ')}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
      <Card title="Dependency relationships"><DependencyGraph graph={s.dependency_graph} /></Card>
      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="Repository layout">
          <ul className="space-y-1 text-sm">{s.layers.map((l) => <li key={l.directory}><Mono>{l.directory}</Mono> <span className="text-slate-500">{l.role} · {l.files} files</span></li>)}</ul>
        </Card>
        <Card title="External dependencies (by import count)">
          <div className="flex flex-wrap gap-1.5">{s.external_dependencies.map((d) => <Badge key={d.name}>{d.name} · {d.references}</Badge>)}</div>
        </Card>
      </div>
    </div>
  )
}

export default function RepositoryOverview() {
  const { repoId } = useParams()
  const qc = useQueryClient()
  const navigate = useNavigate()
  const [ref, setRef] = useState('')
  const repo = useQuery({ queryKey: ['repository', repoId], queryFn: () => api.get<Repository>(`/api/repositories/${repoId}`) })
  const latest = repo.data?.latest_snapshot
  const pending = latest && (latest.status === 'queued' || latest.status === 'running')
  const snapshots = useQuery({ queryKey: ['snapshots', repoId], queryFn: () => api.get<SnapshotBrief[]>(`/api/repositories/${repoId}/snapshots`), refetchInterval: pending ? 2000 : false })
  const lastGood = snapshots.data?.find((s) => s.status === 'succeeded')
  const snapshot = useQuery({ queryKey: ['snapshot', lastGood?.id], queryFn: () => api.get<Snapshot>(`/api/snapshots/${lastGood!.id}`), enabled: !!lastGood })
  const current = snapshots.data?.[0]
  const currentStatus = current?.status
  useEffect(() => {
    // When a polled analysis finishes, refresh the repository header too.
    if (currentStatus) qc.invalidateQueries({ queryKey: ['repository', repoId] })
  }, [currentStatus, qc, repoId])

  const analyze = useMutation({
    mutationFn: () => api.post(`/api/repositories/${repoId}/analyze`, ref ? { ref } : {}),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['repository', repoId] }); qc.invalidateQueries({ queryKey: ['snapshots', repoId] }) },
  })
  const disconnect = useMutation({
    mutationFn: () => api.del(`/api/repositories/${repoId}`),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['repositories'] }); navigate('/app/repositories') },
  })

  if (repo.isLoading) return <Loading />
  if (repo.error || !repo.data) return <ErrorState error={repo.error} onRetry={repo.refetch} />
  const r = repo.data
  return (
    <>
      <PageHeader
        crumbs={[{ label: 'Repositories', to: '/app/repositories' }, { label: r.full_name }]}
        title={r.full_name}
        subtitle={<>{r.description ?? 'No description'} {r.html_url && <a className="ml-1 text-brand-600 hover:underline" href={r.html_url} target="_blank" rel="noreferrer noopener">GitHub ↗</a>}</>}
        actions={<>
          <Link to={`/app/repositories/${r.id}/explorer`} className="rounded-md border border-slate-300 px-3 py-1.5 text-sm font-medium hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800">Explore code</Link>
          <Link to={`/app/repositories/${r.id}/pulls`} className="rounded-md border border-slate-300 px-3 py-1.5 text-sm font-medium hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800">Pull requests</Link>
          <Link to={`/app/repositories/${r.id}/testing`} className="rounded-md border border-slate-300 px-3 py-1.5 text-sm font-medium hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800">Testing</Link>
        </>}
      />
      <Card className="mb-6" title="Analysis">
        <div className="flex flex-wrap items-center gap-3 text-sm">
          {current ? <>
            <StatusBadge status={current.status} />
            <span>ref <Mono>{current.ref}</Mono> at <Mono>{shortSha(current.commit_sha)}</Mono></span>
            <span className="text-slate-500">{timeAgo(current.finished_at ?? current.created_at)}</span>
            {current.error && <span className="text-red-600">{current.error}</span>}
          </> : <span className="text-slate-500">Never analyzed.</span>}
          <div className="ml-auto flex items-center gap-2">
            <Input aria-label="Branch, tag or commit to analyze" placeholder={r.default_branch} value={ref} onChange={(e) => setRef(e.target.value)} className="w-40" />
            <Button onClick={() => analyze.mutate()} loading={analyze.isPending} disabled={!!pending}>{pending ? 'Analyzing…' : 'Analyze'}</Button>
          </div>
        </div>
        <InlineError error={analyze.error} />
      </Card>
      {snapshot.isLoading ? <Loading label="Loading analysis…" /> : snapshot.data ? <SummaryView repo={r} snapshot={snapshot.data} /> : !pending && <EmptyState title="No successful analysis yet" description="Run an analysis to build the repository intelligence dashboard." />}
      <div className="mt-10 border-t border-slate-200 pt-4 dark:border-slate-800">
        <Button variant="ghost" className="text-red-600" onClick={() => { if (confirm(`Disconnect ${r.full_name}? Its analyses, pull requests, reviews and test history in CodeForge will be deleted. Nothing on GitHub is changed.`)) disconnect.mutate() }}>
          Disconnect repository
        </Button>
        <InlineError error={disconnect.error} />
      </div>
    </>
  )
}
