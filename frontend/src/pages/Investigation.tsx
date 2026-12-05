import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { Badge, Button, Card, ErrorState, Field, InlineError, Loading, Mono, PageHeader, Select, StatusBadge, Textarea } from '../components/ui'
import { api } from '../services/api'
import type { Investigation } from '../types/api'
import { timeAgo } from '../utils/format'

const strengthTone = { strong: 'red', moderate: 'amber', weak: 'gray' } as const

export default function InvestigationPage() {
  const { invId } = useParams()
  const qc = useQueryClient()
  const [cause, setCause] = useState('')
  const [evidence, setEvidence] = useState('')
  const [note, setNote] = useState('')
  const inv = useQuery({ queryKey: ['investigation', invId], queryFn: () => api.get<Investigation>(`/api/investigations/${invId}`) })
  const done = (data: Investigation) => qc.setQueryData(['investigation', invId], data)
  const confirm = useMutation({ mutationFn: () => api.post<Investigation>(`/api/investigations/${invId}/confirm`, { cause, evidence }), onSuccess: done })
  const addNote = useMutation({ mutationFn: () => api.post<Investigation>(`/api/investigations/${invId}/notes`, { text: note }), onSuccess: (d) => { done(d); setNote('') } })
  const setStatus = useMutation({ mutationFn: (status: string) => api.patch<Investigation>(`/api/investigations/${invId}`, { status }), onSuccess: done })
  if (inv.isLoading) return <Loading />
  if (inv.error || !inv.data) return <ErrorState error={inv.error} onRetry={inv.refetch} />
  const i = inv.data
  const fileLink = (path: string, line?: number) => <Link className="hover:underline" to={`/app/repositories/${i.repository_id}/explorer?path=${encodeURIComponent(path)}${line ? `&line=${line}` : ''}`}><Mono>{path}{line ? `:${line}` : ''}</Mono></Link>
  return (
    <>
      <PageHeader
        crumbs={[{ label: 'Debugging', to: '/app/investigations' }, { label: `#${i.id}` }]}
        title={i.title}
        subtitle={<>{i.test_run_id && <Link className="text-brand-600 hover:underline" to={`/app/test-runs/${i.test_run_id}`}>test run #{i.test_run_id}</Link>}{i.regression_report_id && <> · <Link className="text-brand-600 hover:underline" to={`/app/regressions/${i.regression_report_id}`}>regression report #{i.regression_report_id}</Link></>} · opened {timeAgo(i.created_at)}</>}
        actions={<><StatusBadge status={i.status} /><Select aria-label="Investigation status" className="w-40" value={i.status} onChange={(e) => setStatus.mutate(e.target.value)}><option value="open">open</option><option value="root_cause_confirmed" disabled={!i.confirmed_cause}>root cause confirmed</option><option value="closed">closed</option></Select></>}
      />
      <InlineError error={setStatus.error} />
      <div className="grid gap-6 xl:grid-cols-2">
        <Card title="1 · Observed failures" actions={<Badge tone="blue">facts from test results</Badge>}>
          <ul className="space-y-4">
            {i.failure_groups.map((g) => (
              <li key={g.signature} className="text-sm">
                <p className="font-medium"><Badge tone="red">{g.exception_type}</Badge> {g.sample_message || g.signature}</p>
                <p className="mt-0.5 font-mono text-xs text-slate-500">signature: {g.signature}</p>
                <p className="mt-1 text-xs">{g.tests.length} test(s): {g.tests.slice(0, 6).map((t) => <Mono key={t} className="mr-1">{t}</Mono>)}{g.tests.length > 6 && '…'}</p>
                {g.frames.length > 0 && <div className="mt-1 text-xs">Stack frames in this repository: {g.frames.slice(0, 6).map((f) => <span key={`${f.path}:${f.line}`} className="mr-2">{fileLink(f.path, f.line)} <span className="text-slate-500">in {f.function}</span></span>)}</div>}
              </li>
            ))}
          </ul>
        </Card>
        <Card title="2 · Suspected causes" actions={<Badge tone="amber">hypotheses, not conclusions</Badge>}>
          {i.suspected_causes.length === 0 ? <p className="text-sm text-slate-500">No file could be linked to these failures with evidence. Notes below explain what data was missing.</p> : (
            <ol className="space-y-3">
              {i.suspected_causes.map((s, idx) => (
                <li key={s.path} className="text-sm">
                  <p>{idx + 1}. {fileLink(s.path)} <Badge tone={strengthTone[s.strength as keyof typeof strengthTone] ?? 'gray'}>{s.strength} evidence</Badge> {s.modified_in_change && <Badge tone="violet">modified in change</Badge>}</p>
                  <ul className="mt-1 ml-5 list-disc text-xs text-slate-600 dark:text-slate-400">{s.evidence.map((e) => <li key={e}>{e}</li>)}</ul>
                </li>
              ))}
            </ol>
          )}
          <p className="mt-3 text-xs text-slate-500">Ranking uses documented weights: stack-frame match (3), changed line in a stack frame (+4), test imports changed module (2), name overlap (1), changed in PR (1), shared across failure groups (+1 each).</p>
        </Card>
      </div>
      <Card className="mt-6" title="Suggested debugging approach">
        <ol className="list-decimal space-y-1 pl-5 text-sm">{i.debugging_steps.map((s) => <li key={s}>{s.split('`').map((p, j) => (j % 2 ? <Mono key={j}>{p}</Mono> : p))}</li>)}</ol>
      </Card>
      <Card className="mt-6" title="3 · Confirmed root cause" actions={i.confirmed_cause ? <Badge tone="green">confirmed by a person</Badge> : <Badge>not confirmed</Badge>}>
        {i.confirmed_cause ? (
          <div className="space-y-2 text-sm">
            <p className="font-medium">{i.confirmed_cause}</p>
            <p><span className="text-slate-500">Evidence:</span> {i.confirmation_evidence}</p>
            <p className="text-xs text-slate-500">Confirmed {timeAgo(i.confirmed_at)}</p>
          </div>
        ) : (
          <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); confirm.mutate() }}>
            <p className="text-sm text-slate-500">Only confirm a cause after verifying it, for example by reverting the change or reproducing the failure in isolation.</p>
            <Field label="Root cause">{(id) => <Textarea id={id} rows={2} required minLength={10} value={cause} onChange={(e) => setCause(e.target.value)} />}</Field>
            <Field label="How it was verified" hint="Describe the experiment and its result (at least 20 characters).">{(id) => <Textarea id={id} rows={3} required minLength={20} value={evidence} onChange={(e) => setEvidence(e.target.value)} />}</Field>
            <InlineError error={confirm.error} />
            <Button type="submit" loading={confirm.isPending}>Confirm root cause</Button>
          </form>
        )}
      </Card>
      <Card className="mt-6" title="Investigation history">
        <ul className="space-y-2 text-sm">
          {i.notes.map((n, idx) => <li key={idx} className={n.system ? 'text-slate-500 italic' : ''}>{n.text} <span className="text-xs text-slate-400">{timeAgo(n.at)}</span></li>)}
          {i.notes.length === 0 && <li className="text-slate-500">No notes yet.</li>}
        </ul>
        <form className="mt-3 flex gap-2" onSubmit={(e) => { e.preventDefault(); if (note.trim()) addNote.mutate() }}>
          <Textarea aria-label="Add a note" rows={1} placeholder="Record what you tried and what happened" value={note} onChange={(e) => setNote(e.target.value)} />
          <Button type="submit" variant="secondary" loading={addNote.isPending}>Add note</Button>
        </form>
      </Card>
    </>
  )
}
