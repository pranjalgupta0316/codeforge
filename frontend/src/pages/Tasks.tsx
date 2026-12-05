import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { FormEvent } from 'react'
import { useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { useRepositories } from '../components/RepoPicker'
import { Badge, Button, Card, cx, EmptyState, ErrorState, Field, InlineError, Input, Loading, Modal, Mono, PageHeader, Select, ShowMore, StatusBadge, Textarea } from '../components/ui'
import { usePagedList } from '../hooks/usePagedList'
import { api } from '../services/api'
import type { Member, Project, Pull, Task, TaskPriority, TaskStatus } from '../types/api'
import { timeAgo } from '../utils/format'

const STATUSES: TaskStatus[] = ['backlog', 'todo', 'in_progress', 'in_review', 'done', 'cancelled']
const PRIORITIES: TaskPriority[] = ['low', 'medium', 'high', 'critical']
const priorityTone = { low: 'gray', medium: 'blue', high: 'amber', critical: 'red' } as const

function NewProjectDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const repos = useRepositories()
  const [form, setForm] = useState({ name: '', description: '', repository_id: '' })
  const create = useMutation({
    mutationFn: () => api.post<Project>('/api/projects', { name: form.name, description: form.description || null, repository_id: form.repository_id ? Number(form.repository_id) : null }),
    onSuccess: (p) => { qc.invalidateQueries({ queryKey: ['projects'] }); onClose(); navigate(`/app/tasks/${p.id}`) },
  })
  return (
    <Modal open={open} onClose={onClose} title="New project">
      <form className="space-y-3" onSubmit={(e: FormEvent) => { e.preventDefault(); create.mutate() }}>
        <Field label="Name">{(id) => <Input id={id} required maxLength={160} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />}</Field>
        <Field label="Description">{(id) => <Textarea id={id} rows={3} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />}</Field>
        <Field label="Repository (optional)">{(id) => (
          <Select id={id} value={form.repository_id} onChange={(e) => setForm({ ...form, repository_id: e.target.value })}>
            <option value="">None</option>
            {(repos.data ?? []).map((r) => <option key={r.id} value={r.id}>{r.full_name}</option>)}
          </Select>
        )}</Field>
        <InlineError error={create.error} />
        <div className="flex justify-end gap-2"><Button type="button" variant="secondary" onClick={onClose}>Cancel</Button><Button type="submit" loading={create.isPending}>Create project</Button></div>
      </form>
    </Modal>
  )
}

function NewTaskDialog({ project, open, onClose }: { project: Project; open: boolean; onClose: () => void }) {
  const qc = useQueryClient()
  const [form, setForm] = useState({ title: '', kind: 'task', priority: 'medium', description: '', technical_requirements: '', criteria: '', expected_paths: '', branch: '' })
  const create = useMutation({
    mutationFn: () => api.post<Task>(`/api/projects/${project.id}/tasks`, {
      title: form.title, kind: form.kind, priority: form.priority, description: form.description || null, technical_requirements: form.technical_requirements || null,
      branch: form.branch || null, acceptance_criteria: form.criteria.split('\n').filter((l) => l.trim()), expected_paths: form.expected_paths.split('\n').filter((l) => l.trim()),
    }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['tasks', project.id] }); qc.invalidateQueries({ queryKey: ['projects'] }); onClose(); setForm({ ...form, title: '', description: '', criteria: '', expected_paths: '' }) },
  })
  return (
    <Modal open={open} onClose={onClose} title="New task">
      <form className="space-y-3" onSubmit={(e: FormEvent) => { e.preventDefault(); create.mutate() }}>
        <Field label="Title">{(id) => <Input id={id} required maxLength={300} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} />}</Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Type">{(id) => <Select id={id} value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}><option value="task">Task</option><option value="feature">Feature</option><option value="bug">Bug</option></Select>}</Field>
          <Field label="Priority">{(id) => <Select id={id} value={form.priority} onChange={(e) => setForm({ ...form, priority: e.target.value })}>{PRIORITIES.map((p) => <option key={p}>{p}</option>)}</Select>}</Field>
        </div>
        <Field label="Description">{(id) => <Textarea id={id} rows={3} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />}</Field>
        <Field label="Technical requirements">{(id) => <Textarea id={id} rows={2} value={form.technical_requirements} onChange={(e) => setForm({ ...form, technical_requirements: e.target.value })} />}</Field>
        <Field label="Acceptance criteria" hint="One per line.">{(id) => <Textarea id={id} rows={3} value={form.criteria} onChange={(e) => setForm({ ...form, criteria: e.target.value })} />}</Field>
        <Field label="Expected files" hint="One path or glob per line (e.g. app/payments/*.py). Used to compare against the linked pull request.">{(id) => <Textarea id={id} rows={2} className="font-mono" value={form.expected_paths} onChange={(e) => setForm({ ...form, expected_paths: e.target.value })} />}</Field>
        <Field label="Branch">{(id) => <Input id={id} value={form.branch} onChange={(e) => setForm({ ...form, branch: e.target.value })} />}</Field>
        <InlineError error={create.error} />
        <div className="flex justify-end gap-2"><Button type="button" variant="secondary" onClick={onClose}>Cancel</Button><Button type="submit" loading={create.isPending}>Create task</Button></div>
      </form>
    </Modal>
  )
}

function TaskDetail({ project, taskId, onClose }: { project: Project; taskId: number; onClose: () => void }) {
  const qc = useQueryClient()
  const task = useQuery({ queryKey: ['task', taskId], queryFn: () => api.get<Task>(`/api/tasks/${taskId}`) })
  const members = useQuery({ queryKey: ['members', project.organization_id], queryFn: () => api.get<Member[]>(`/api/organizations/${project.organization_id}/members`) })
  const repoId = task.data?.repository_id ?? project.repository_id
  const pulls = useQuery({ queryKey: ['pulls', repoId], queryFn: () => api.get<Pull[]>(`/api/repositories/${repoId}/pulls`), enabled: !!repoId })
  const comparison = useQuery({ queryKey: ['comparison', taskId, task.data?.pull_request_id], queryFn: () => api.get<{ expected_and_changed: Record<string, string[]>; expected_but_untouched: string[]; changed_but_not_expected: string[]; changed_files: number; criteria_met: number; criteria_total: number; note: string | null }>(`/api/tasks/${taskId}/change-comparison`), enabled: !!task.data?.pull_request_id })
  const refresh = () => { qc.invalidateQueries({ queryKey: ['task', taskId] }); qc.invalidateQueries({ queryKey: ['tasks', project.id] }); qc.invalidateQueries({ queryKey: ['comparison', taskId] }) }
  const update = useMutation({ mutationFn: (body: Record<string, unknown>) => api.patch(`/api/tasks/${taskId}`, body), onSuccess: refresh })
  const [newCriterion, setNewCriterion] = useState('')
  const addCriterion = useMutation({ mutationFn: () => api.post(`/api/tasks/${taskId}/criteria`, { text: newCriterion }), onSuccess: () => { setNewCriterion(''); refresh() } })
  const setMet = useMutation({ mutationFn: ({ id, is_met, evidence }: { id: number; is_met: boolean; evidence?: string }) => api.patch(`/api/criteria/${id}`, { is_met, ...(evidence ? { evidence } : {}) }), onSuccess: refresh })
  const del = useMutation({ mutationFn: () => api.del(`/api/tasks/${taskId}`), onSuccess: () => { refresh(); onClose() } })

  if (task.isLoading) return <Loading />
  if (task.error || !task.data) return <ErrorState error={task.error} />
  const t = task.data
  const name = (id: number | null) => members.data?.find((m) => m.user_id === id)?.display_name ?? (id ? `user #${id}` : 'system')
  return (
    <div className="space-y-4">
      <div className="flex items-start justify-between gap-2">
        <div>
          <p className="text-xs text-slate-500">#{t.id} · {t.kind}</p>
          <h2 className="text-lg font-semibold">{t.title}</h2>
        </div>
        <Button variant="ghost" aria-label="Close task" onClick={onClose}>✕</Button>
      </div>
      {t.description && <p className="text-sm whitespace-pre-wrap">{t.description}</p>}
      {t.technical_requirements && <div><p className="text-xs font-semibold uppercase text-slate-500">Technical requirements</p><p className="text-sm whitespace-pre-wrap">{t.technical_requirements}</p></div>}
      <div className="grid grid-cols-2 gap-3">
        <Field label="Status">{(id) => <Select id={id} value={t.status} onChange={(e) => update.mutate({ status: e.target.value })}>{STATUSES.map((s) => <option key={s} value={s}>{s.replace('_', ' ')}</option>)}</Select>}</Field>
        <Field label="Priority">{(id) => <Select id={id} value={t.priority} onChange={(e) => update.mutate({ priority: e.target.value })}>{PRIORITIES.map((p) => <option key={p}>{p}</option>)}</Select>}</Field>
        <Field label="Assignee">{(id) => <Select id={id} value={t.assignee_id ?? ''} onChange={(e) => update.mutate({ assignee_id: e.target.value ? Number(e.target.value) : null })}><option value="">Unassigned</option>{(members.data ?? []).map((m) => <option key={m.user_id} value={m.user_id}>{m.display_name}</option>)}</Select>}</Field>
        <Field label="Pull request">{(id) => <Select id={id} value={t.pull_request_id ?? ''} disabled={!repoId} onChange={(e) => update.mutate({ pull_request_id: e.target.value ? Number(e.target.value) : null })}><option value="">{repoId ? 'None' : 'Link a repository to the project first'}</option>{(pulls.data ?? []).map((p) => <option key={p.id} value={p.id}>#{p.number} {p.title}</option>)}</Select>}</Field>
      </div>
      <InlineError error={update.error} />
      {t.branch && <p className="text-sm">Branch <Mono>{t.branch}</Mono></p>}

      <div>
        <p className="mb-1 text-sm font-semibold">Acceptance criteria ({t.criteria.filter((c) => c.is_met).length}/{t.criteria.length} met)</p>
        <ul className="space-y-1.5">
          {t.criteria.map((c) => (
            <li key={c.id} className="flex items-start gap-2 text-sm">
              <input type="checkbox" aria-label={`Criterion met: ${c.text}`} className="mt-1" checked={c.is_met} onChange={(e) => {
                if (e.target.checked) {
                  const evidence = prompt('What evidence shows this criterion is met? (test name, PR, review…)')
                  if (evidence?.trim()) setMet.mutate({ id: c.id, is_met: true, evidence })
                } else setMet.mutate({ id: c.id, is_met: false })
              }} />
              <span>{c.text}{c.evidence && <span className="block text-xs text-slate-500">Evidence: {c.evidence}</span>}</span>
            </li>
          ))}
        </ul>
        <InlineError error={setMet.error} />
        <form className="mt-2 flex gap-2" onSubmit={(e) => { e.preventDefault(); if (newCriterion.trim()) addCriterion.mutate() }}>
          <Input aria-label="New acceptance criterion" placeholder="Add a criterion" value={newCriterion} onChange={(e) => setNewCriterion(e.target.value)} />
          <Button type="submit" variant="secondary" loading={addCriterion.isPending}>Add</Button>
        </form>
      </div>

      {t.pull_request_id && (
        <div className="rounded-md border border-slate-200 p-3 dark:border-slate-800">
          <p className="mb-2 text-sm font-semibold">Expected vs actual changes <Link className="ml-1 text-xs font-normal text-brand-600 hover:underline" to={`/app/pulls/${t.pull_request_id}`}>open review</Link></p>
          {comparison.isLoading ? <Loading /> : comparison.error ? <InlineError error={comparison.error} /> : comparison.data && (
            <div className="space-y-2 text-sm">
              {comparison.data.note && <p className="text-xs text-amber-600">{comparison.data.note}</p>}
              <p className="text-emerald-700 dark:text-emerald-400">Expected and changed: {Object.keys(comparison.data.expected_and_changed).length ? Object.entries(comparison.data.expected_and_changed).map(([p, f]) => <span key={p} className="block font-mono text-xs">{p} → {f.join(', ')}</span>) : 'none'}</p>
              <p className="text-amber-700 dark:text-amber-400">Expected but untouched: {comparison.data.expected_but_untouched.length ? <span className="font-mono text-xs">{comparison.data.expected_but_untouched.join(', ')}</span> : 'none'}</p>
              <p>Changed but not expected: {comparison.data.changed_but_not_expected.length ? <span className="font-mono text-xs">{comparison.data.changed_but_not_expected.join(', ')}</span> : 'none'}</p>
            </div>
          )}
        </div>
      )}

      <div>
        <p className="mb-1 text-sm font-semibold">History</p>
        <ol className="space-y-1 border-l border-slate-200 pl-3 text-xs text-slate-600 dark:border-slate-800 dark:text-slate-400">
          {(t.events ?? []).map((e) => (
            <li key={e.id}>
              <span className="font-medium">{name(e.actor_id)}</span> {e.kind.replace(/_/g, ' ')}
              {'from' in e.data && <> from <Mono>{String(e.data.from ?? '—')}</Mono> to <Mono>{String(e.data.to ?? '—')}</Mono></>}
              {'text' in e.data && <> “{String(e.data.text)}”</>}
              <span className="ml-1 text-slate-400">{timeAgo(e.created_at)}</span>
            </li>
          ))}
        </ol>
      </div>
      <Button variant="ghost" className="text-red-600" onClick={() => confirm('Delete this task and its history?') && del.mutate()}>Delete task</Button>
    </div>
  )
}

export default function Tasks() {
  const { projectId } = useParams()
  const [params, setParams] = useSearchParams()
  const [newProject, setNewProject] = useState(false)
  const [newTask, setNewTask] = useState(false)
  const [statusFilter, setStatusFilter] = useState('')
  const projects = useQuery({ queryKey: ['projects'], queryFn: () => api.get<Project[]>('/api/projects') })
  const current = projects.data?.find((p) => String(p.id) === projectId) ?? (projectId ? undefined : projects.data?.[0])
  const tasks = usePagedList<Task>(['tasks', current?.id, statusFilter, 'paged'], `/api/projects/${current?.id}/tasks`, { query: { status_filter: statusFilter }, enabled: !!current })
  const selectedTask = params.get('task') ? Number(params.get('task')) : null

  if (projects.isLoading) return <Loading />
  if (projects.error) return <ErrorState error={projects.error} onRetry={projects.refetch} />
  return (
    <>
      <PageHeader title="Tasks" subtitle="Issues, features and bugs with acceptance criteria and implementation history." actions={<><Button variant="secondary" onClick={() => setNewProject(true)}>New project</Button>{current && <Button onClick={() => setNewTask(true)}>New task</Button>}</>} />
      <NewProjectDialog open={newProject} onClose={() => setNewProject(false)} />
      {current && <NewTaskDialog project={current} open={newTask} onClose={() => setNewTask(false)} />}
      {!projects.data?.length ? (
        <EmptyState title="No projects yet" description="Projects group tasks, usually per repository or initiative." action={<Button onClick={() => setNewProject(true)}>Create a project</Button>} />
      ) : (
        <div className="grid gap-4 lg:grid-cols-[220px_1fr]">
          <nav aria-label="Projects" className="space-y-0.5">
            {projects.data.map((p) => (
              <Link key={p.id} to={`/app/tasks/${p.id}`} className={cx('block rounded-md px-3 py-1.5 text-sm', current?.id === p.id ? 'bg-slate-100 font-medium dark:bg-slate-800' : 'hover:bg-slate-50 dark:hover:bg-slate-900')}>
                {p.name}
                <span className="ml-1 text-xs text-slate-500">{Object.entries(p.task_counts).filter(([s]) => s !== 'done' && s !== 'cancelled').reduce((a, [, n]) => a + n, 0)} open</span>
              </Link>
            ))}
          </nav>
          {current ? (
            <div className={cx('grid gap-4', selectedTask != null && 'xl:grid-cols-[1fr_420px]')}>
              <Card title={current.name} actions={<Select aria-label="Filter by status" className="w-36" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}><option value="">All statuses</option>{STATUSES.map((s) => <option key={s} value={s}>{s.replace('_', ' ')}</option>)}</Select>}>
                {tasks.isLoading ? <Loading /> : tasks.error ? <ErrorState error={tasks.error} /> : !tasks.data?.length ? (
                  <EmptyState title="No tasks" description={statusFilter ? 'No tasks with this status.' : 'Create the first task for this project.'} action={!statusFilter && <Button onClick={() => setNewTask(true)}>New task</Button>} />
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full text-sm">
                      <thead className="text-left text-xs text-slate-500"><tr><th className="py-1">Title</th><th>Status</th><th>Priority</th><th>Criteria</th><th>Updated</th></tr></thead>
                      <tbody>
                        {tasks.data.map((t) => (
                          <tr key={t.id} className={cx('cursor-pointer border-t border-slate-100 hover:bg-slate-50 dark:border-slate-800 dark:hover:bg-slate-800/50', selectedTask === t.id && 'bg-brand-50/60 dark:bg-brand-950/30')} onClick={() => setParams({ task: String(t.id) })}>
                            <td className="py-2"><button className="text-left hover:underline" onClick={() => setParams({ task: String(t.id) })}>{t.kind === 'bug' && <Badge tone="red">bug</Badge>} {t.title}</button></td>
                            <td><StatusBadge status={t.status} /></td>
                            <td><Badge tone={priorityTone[t.priority]}>{t.priority}</Badge></td>
                            <td className="tabular-nums">{t.criteria.filter((c) => c.is_met).length}/{t.criteria.length}</td>
                            <td className="text-xs text-slate-500">{timeAgo(t.updated_at)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
                {tasks.data && <ShowMore shown={tasks.data.length} total={tasks.total} hasMore={!!tasks.hasNextPage} loading={tasks.isFetchingNextPage} onClick={() => tasks.fetchNextPage()} />}
              </Card>
              {selectedTask && <Card><TaskDetail project={current} taskId={selectedTask} onClose={() => setParams({})} /></Card>}
            </div>
          ) : <EmptyState title="Project not found" />}
        </div>
      )}
    </>
  )
}
