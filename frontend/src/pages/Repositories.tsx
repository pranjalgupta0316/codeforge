import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { FormEvent } from 'react'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useRepositories } from '../components/RepoPicker'
import { Badge, Button, Card, EmptyState, ErrorState, Field, InlineError, Input, Loading, Modal, PageHeader, Select, StatusBadge } from '../components/ui'
import { useAuth } from '../hooks/useAuth'
import { api } from '../services/api'
import type { GitHubRepo, Repository } from '../types/api'
import { timeAgo } from '../utils/format'

function ConnectDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { user } = useAuth()
  const qc = useQueryClient()
  const navigate = useNavigate()
  const [fullName, setFullName] = useState('')
  const [orgId, setOrgId] = useState<number | ''>('')
  const github = useQuery({ queryKey: ['github-repos'], queryFn: () => api.get<GitHubRepo[]>('/api/github/repos'), enabled: open && !!user?.github_login })
  const connect = useMutation({
    mutationFn: (name: string) => api.post<Repository>('/api/repositories', { full_name: name.trim().replace(/^https?:\/\/github\.com\//, '').replace(/\.git$/, '').replace(/\/$/, ''), organization_id: orgId || null }),
    onSuccess: (repo) => {
      qc.invalidateQueries({ queryKey: ['repositories'] })
      onClose()
      navigate(`/app/repositories/${repo.id}`)
    },
  })
  const orgs = (user?.organizations ?? []).filter((o) => o.role !== 'viewer')
  return (
    <Modal open={open} title="Connect a repository" onClose={onClose}>
      <form className="space-y-4" onSubmit={(e: FormEvent) => { e.preventDefault(); connect.mutate(fullName) }}>
        <Field label="GitHub repository" hint="owner/name or a github.com URL. Public repositories work without linking GitHub; private ones need a linked account with access.">
          {(id) => <Input id={id} placeholder="e.g. pallets/flask" required value={fullName} onChange={(e) => setFullName(e.target.value)} />}
        </Field>
        {orgs.length > 1 && (
          <Field label="Workspace">{(id) => (
            <Select id={id} value={orgId} onChange={(e) => setOrgId(e.target.value ? Number(e.target.value) : '')}>
              <option value="">Personal workspace</option>
              {orgs.filter((o) => !o.is_personal).map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
            </Select>
          )}</Field>
        )}
        <InlineError error={connect.error} />
        <div className="flex justify-end gap-2">
          <Button type="button" variant="secondary" onClick={onClose}>Cancel</Button>
          <Button type="submit" loading={connect.isPending}>Connect and analyze</Button>
        </div>
      </form>
      {user?.github_login ? (
        <div className="mt-5 border-t border-slate-200 pt-4 dark:border-slate-800">
          <p className="mb-2 text-sm font-medium">Your GitHub repositories</p>
          {github.isLoading && <Loading />}
          {github.error && <InlineError error={github.error} />}
          <ul className="max-h-64 divide-y divide-slate-100 overflow-y-auto dark:divide-slate-800">
            {(github.data ?? []).map((r) => (
              <li key={r.full_name} className="flex items-center justify-between gap-2 py-1.5 text-sm">
                <span className="truncate">{r.full_name} {r.private && <Badge>private</Badge>}</span>
                <Button variant="secondary" disabled={connect.isPending} onClick={() => connect.mutate(r.full_name)}>Connect</Button>
              </li>
            ))}
          </ul>
        </div>
      ) : (
        <p className="mt-4 text-xs text-slate-500">Link GitHub in <Link className="underline" to="/app/settings">Settings</Link> to pick from your repositories, including private ones.</p>
      )}
    </Modal>
  )
}

export default function Repositories() {
  const [open, setOpen] = useState(false)
  const { data, isLoading, error, refetch } = useRepositories()
  return (
    <>
      <PageHeader title="Repositories" subtitle="Connected GitHub repositories and their latest analysis." actions={<Button onClick={() => setOpen(true)}>Connect repository</Button>} />
      <ConnectDialog open={open} onClose={() => setOpen(false)} />
      {isLoading ? <Loading /> : error ? <ErrorState error={error} onRetry={refetch} /> : !data?.length ? (
        <EmptyState title="No repositories yet" description="Connect a repository to analyze its structure, review pull requests and track test results." action={<Button onClick={() => setOpen(true)}>Connect repository</Button>} />
      ) : (
        <Card>
          <ul className="-my-2 divide-y divide-slate-100 dark:divide-slate-800">
            {data.map((r) => (
              <li key={r.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
                <div className="min-w-0">
                  <Link to={`/app/repositories/${r.id}`} className="font-medium hover:underline">{r.full_name}</Link>
                  {r.is_private && <span className="ml-2"><Badge>private</Badge></span>}
                  <p className="truncate text-sm text-slate-500">{r.description ?? 'No description'}</p>
                </div>
                <div className="flex items-center gap-3 text-xs text-slate-500">
                  {r.primary_language && <span>{r.primary_language}</span>}
                  <span>★ {r.stars}</span>
                  {r.latest_snapshot ? <StatusBadge status={r.latest_snapshot.status} /> : <Badge>not analyzed</Badge>}
                  <span>{r.latest_snapshot ? `analyzed ${timeAgo(r.latest_snapshot.finished_at ?? r.latest_snapshot.created_at)}` : ''}</span>
                </div>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </>
  )
}
