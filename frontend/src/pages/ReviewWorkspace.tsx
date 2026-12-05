import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { useParams } from 'react-router-dom'
import { FileDiff } from '../components/DiffView'
import { Badge, Button, Card, cx, EmptyState, ErrorState, InlineError, Loading, Mono, PageHeader, Select, SeverityBadge, StatusBadge, Textarea } from '../components/ui'
import { api } from '../services/api'
import type { Finding, FindingStatus, PullDetail, Review } from '../types/api'
import { shortSha, timeAgo } from '../utils/format'

const SEV_ORDER = ['critical', 'high', 'medium', 'low', 'info']

function FindingCard({ finding, reviewId, active, onComment }: { finding: Finding; reviewId: number; active: boolean; onComment: (body: string, findingId: number) => Promise<unknown> }) {
  const qc = useQueryClient()
  const [note, setNote] = useState(finding.decision_note ?? '')
  const decide = useMutation({
    mutationFn: (status: FindingStatus) => api.patch(`/api/findings/${finding.id}`, { status, note: note || null }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['review', reviewId] }),
  })
  return (
    <article id={`finding-${finding.id}`} className={cx('rounded-md border p-3 text-sm', active ? 'border-brand-500 ring-1 ring-brand-500' : 'border-slate-200 dark:border-slate-800')}>
      <div className="flex flex-wrap items-center gap-1.5">
        <SeverityBadge severity={finding.severity} />
        <Badge tone="violet">{finding.category}</Badge>
        <Badge tone={finding.source === 'ai' ? 'amber' : 'green'} title={finding.source === 'ai' ? 'Model suggestion: not verified' : 'Deterministic analysis'}>{finding.verification}</Badge>
        {finding.confidence !== null && <Badge tone="amber">confidence {Math.round(finding.confidence * 100)}%</Badge>}
        <StatusBadge status={finding.status} />
      </div>
      <h3 className="mt-2 font-semibold">{finding.title}</h3>
      <p className="font-mono text-xs text-slate-500">{finding.file_path}:{finding.line_start}{finding.line_end !== finding.line_start ? `-${finding.line_end}` : ''} · {finding.rule_id}</p>
      <dl className="mt-2 space-y-1.5">
        <div><dt className="text-xs font-semibold text-slate-500">What</dt><dd>{finding.explanation}</dd></div>
        <div><dt className="text-xs font-semibold text-slate-500">Why it matters</dt><dd>{finding.impact}</dd></div>
        {finding.reproduction && <div><dt className="text-xs font-semibold text-slate-500">How to reproduce</dt><dd>{finding.reproduction}</dd></div>}
        <div><dt className="text-xs font-semibold text-slate-500">Suggested fix</dt><dd>{finding.suggestion}</dd></div>
        <div><dt className="text-xs font-semibold text-slate-500">Evidence</dt><dd><pre className="mt-0.5 overflow-x-auto rounded bg-slate-100 p-2 font-mono text-xs whitespace-pre-wrap dark:bg-slate-800">{finding.evidence}</pre></dd></div>
      </dl>
      <div className="mt-3 space-y-2 border-t border-slate-100 pt-2 dark:border-slate-800">
        <Textarea aria-label="Decision note" rows={1} placeholder={['high', 'critical'].includes(finding.severity) ? 'Note (required to reject or dismiss)' : 'Note (optional)'} value={note} onChange={(e) => setNote(e.target.value)} />
        <div className="flex flex-wrap gap-1.5">
          <Button variant="secondary" disabled={decide.isPending} onClick={() => decide.mutate('accepted')}>Accept</Button>
          <Button variant="secondary" disabled={decide.isPending} onClick={() => decide.mutate('rejected')}>Reject (false positive)</Button>
          <Button variant="secondary" disabled={decide.isPending} onClick={() => decide.mutate('dismissed')}>Dismiss</Button>
          {finding.status !== 'open' && <Button variant="ghost" disabled={decide.isPending} onClick={() => decide.mutate('open')}>Reopen</Button>}
          <Button variant="ghost" onClick={() => { const b = prompt('Comment on this finding'); if (b?.trim()) onComment(b, finding.id) }}>Comment</Button>
        </div>
        <InlineError error={decide.error} />
        {finding.decided_at && <p className="text-xs text-slate-500">Decided {timeAgo(finding.decided_at)}{finding.decision_note ? `: ${finding.decision_note}` : ''}</p>}
      </div>
    </article>
  )
}

export default function ReviewWorkspace() {
  const { pullId, reviewId } = useParams()
  const qc = useQueryClient()
  const [chosenReview, setChosenReview] = useState<number | null>(reviewId ? Number(reviewId) : null)
  const [activeFinding, setActiveFinding] = useState<number | null>(null)
  const [filters, setFilters] = useState({ severity: '', status: 'open', category: '' })
  const [verdictNote, setVerdictNote] = useState('')

  const reviewForPull = useQuery({ queryKey: ['review', Number(reviewId)], queryFn: () => api.get<Review>(`/api/reviews/${reviewId}`), enabled: !!reviewId && !pullId })
  const prId = pullId ? Number(pullId) : reviewForPull.data?.pull_request_id
  const pull = useQuery({ queryKey: ['pull', prId], queryFn: () => api.get<PullDetail>(`/api/pulls/${prId}`), enabled: !!prId })
  const selectedReviewId = chosenReview ?? pull.data?.reviews[0]?.id ?? null
  const review = useQuery({
    queryKey: ['review', selectedReviewId],
    queryFn: () => api.get<Review>(`/api/reviews/${selectedReviewId}`),
    enabled: !!selectedReviewId,
    refetchInterval: (q) => (q.state.data && ['queued', 'running'].includes(q.state.data.status) ? 2000 : false),
  })
  useEffect(() => {
    if (activeFinding) document.getElementById(`finding-${activeFinding}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  }, [activeFinding])

  const invalidate = () => { qc.invalidateQueries({ queryKey: ['review', selectedReviewId] }); qc.invalidateQueries({ queryKey: ['pull', prId] }) }
  const rerun = useMutation({ mutationFn: () => api.post<{ id: number }>(`/api/pulls/${prId}/reviews`), onSuccess: (r) => { setChosenReview(r.id); invalidate() } })
  const refresh = useMutation({ mutationFn: () => api.post(`/api/pulls/${prId}/refresh`), onSuccess: invalidate })
  const comment = useMutation({ mutationFn: (body: { body: string; file_path?: string; line?: number; finding_id?: number }) => api.post(`/api/reviews/${selectedReviewId}/comments`, body), onSuccess: invalidate })
  const verdict = useMutation({ mutationFn: (v: string) => api.post(`/api/reviews/${selectedReviewId}/verdict`, { verdict: v, note: verdictNote || null }), onSuccess: invalidate })

  const findings = useMemo(() => {
    const all = review.data?.findings ?? []
    return all
      .filter((f) => (!filters.severity || f.severity === filters.severity) && (!filters.status || f.status === filters.status) && (!filters.category || f.category === filters.category))
      .sort((a, b) => SEV_ORDER.indexOf(a.severity) - SEV_ORDER.indexOf(b.severity))
  }, [review.data, filters])

  if (pull.isLoading || reviewForPull.isLoading) return <Loading />
  if (pull.error || reviewForPull.error || !pull.data) return <ErrorState error={pull.error ?? reviewForPull.error} />
  const p = pull.data
  const r = review.data
  const blocking = (r?.findings ?? []).filter((f) => f.status === 'open' && ['high', 'critical'].includes(f.severity)).length
  const counts = SEV_ORDER.map((s) => [s, (r?.findings ?? []).filter((f) => f.severity === s).length] as const).filter(([, n]) => n)

  return (
    <>
      <PageHeader
        crumbs={[{ label: 'Pull requests', to: `/app/repositories/${p.repository_id}/pulls` }, { label: `#${p.number}` }]}
        title={<>#{p.number} {p.title}</>}
        subtitle={<><Mono>{p.head_ref}</Mono> → <Mono>{p.base_ref}</Mono> · {p.author_login} · <span className="text-emerald-600">+{p.additions}</span> <span className="text-red-600">−{p.deletions}</span> · {p.files.length} files {p.html_url && <a className="ml-1 text-brand-600 hover:underline" href={p.html_url} target="_blank" rel="noreferrer noopener">GitHub ↗</a>}</>}
        actions={<>
          {p.reviews.length > 1 && <Select aria-label="Review run" className="w-48" value={selectedReviewId ?? ''} onChange={(e) => setChosenReview(Number(e.target.value))}>{p.reviews.map((rv) => <option key={rv.id} value={rv.id}>Review #{rv.id} · {shortSha(rv.head_sha)} · {timeAgo(rv.created_at)}</option>)}</Select>}
          <Button variant="secondary" loading={refresh.isPending} onClick={() => refresh.mutate()}>Sync from GitHub</Button>
          <Button loading={rerun.isPending} onClick={() => rerun.mutate()}>Run review</Button>
        </>}
      />
      <InlineError error={refresh.error ?? rerun.error} />
      {!r ? (review.isLoading ? <Loading /> : <EmptyState title="Not reviewed yet" description="Run the automated review to analyze this pull request." action={<Button onClick={() => rerun.mutate()}>Run review</Button>} />) : (
        <div className="grid gap-6 xl:grid-cols-[1fr_420px]">
          <div className="min-w-0 space-y-4">
            {r.is_stale && <p className="rounded-md bg-amber-50 p-3 text-sm text-amber-800 dark:bg-amber-950/40 dark:text-amber-300">This review ran on {shortSha(r.head_sha)}, but the pull request head is now {shortSha(p.head_sha)}. Run a new review before approving.</p>}
            {p.files.map((f) => (
              <FileDiff key={f.path} file={f} findings={(r.findings ?? []).filter((x) => x.file_path === f.path)} comments={r.comments}
                onSelectFinding={(id) => { setFilters({ severity: '', status: '', category: '' }); setActiveFinding(id) }}
                onComment={(path, line, body) => comment.mutateAsync({ body, file_path: path, line })} />
            ))}
          </div>
          <aside className="space-y-4 xl:sticky xl:top-4 xl:max-h-[calc(100vh-2rem)] xl:overflow-y-auto">
            <Card title="Review" actions={<StatusBadge status={r.status} />}>
              {['queued', 'running'].includes(r.status) ? <Loading label="Analyzing changes…" /> : r.status === 'failed' ? <p className="text-sm text-red-600">{r.error}</p> : (
                <div className="space-y-3 text-sm">
                  <div className="flex flex-wrap gap-1.5">{counts.length ? counts.map(([s, n]) => <span key={s} className="flex items-center gap-1"><SeverityBadge severity={s} />×{n}</span>) : <span className="text-slate-500">No findings.</span>}</div>
                  <p className="text-xs text-slate-500">Analyzers: {r.analyzers.join(', ')}. No AI analysis was used.</p>
                  {r.verdict ? (
                    <p>Verdict: <StatusBadge status={r.verdict} /> {timeAgo(r.verdict_at)}{r.verdict_note && <span className="block text-slate-500">“{r.verdict_note}”</span>}</p>
                  ) : (
                    <>
                      <Textarea aria-label="Verdict note" rows={2} placeholder="Summary for the author (optional)" value={verdictNote} onChange={(e) => setVerdictNote(e.target.value)} />
                      <div className="flex flex-wrap gap-2">
                        <Button disabled={blocking > 0 || r.is_stale} title={blocking ? 'Decide all open high/critical findings first' : undefined} loading={verdict.isPending} onClick={() => verdict.mutate('approve')}>Approve</Button>
                        <Button variant="danger" loading={verdict.isPending} onClick={() => verdict.mutate('request_changes')}>Request changes</Button>
                        <Button variant="secondary" loading={verdict.isPending} onClick={() => verdict.mutate('comment')}>Comment only</Button>
                      </div>
                      {blocking > 0 && <p className="text-xs text-amber-600">{blocking} open high/critical finding(s) must be decided before approval.</p>}
                      <InlineError error={verdict.error} />
                    </>
                  )}
                </div>
              )}
            </Card>
            <Card title={`Findings (${findings.length})`}>
              <div className="mb-3 grid grid-cols-3 gap-2">
                <Select aria-label="Filter by severity" value={filters.severity} onChange={(e) => setFilters({ ...filters, severity: e.target.value })}><option value="">Any severity</option>{SEV_ORDER.map((s) => <option key={s}>{s}</option>)}</Select>
                <Select aria-label="Filter by status" value={filters.status} onChange={(e) => setFilters({ ...filters, status: e.target.value })}><option value="">Any status</option>{['open', 'accepted', 'rejected', 'dismissed'].map((s) => <option key={s}>{s}</option>)}</Select>
                <Select aria-label="Filter by category" value={filters.category} onChange={(e) => setFilters({ ...filters, category: e.target.value })}><option value="">Any category</option>{['correctness', 'security', 'performance', 'maintainability', 'reliability', 'compatibility'].map((s) => <option key={s}>{s}</option>)}</Select>
              </div>
              <div className="space-y-3">
                {findings.length === 0 && <p className="text-sm text-slate-500">No findings match these filters.</p>}
                {findings.map((f) => <FindingCard key={f.id} finding={f} reviewId={r.id} active={activeFinding === f.id} onComment={(body, finding_id) => comment.mutateAsync({ body, finding_id, file_path: f.file_path, line: f.line_start })} />)}
              </div>
            </Card>
            {r.comments.length > 0 && (
              <Card title={`Comments (${r.comments.length})`}>
                <ul className="space-y-2 text-sm">{r.comments.map((c) => <li key={c.id}><p className="whitespace-pre-wrap">{c.body}</p><p className="text-xs text-slate-500">{c.file_path ? `${c.file_path}:${c.line} · ` : ''}{timeAgo(c.created_at)}</p></li>)}</ul>
              </Card>
            )}
          </aside>
        </div>
      )}
    </>
  )
}
