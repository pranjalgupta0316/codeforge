import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { NoRepositories, RepoPicker, useRepositories } from '../components/RepoPicker'
import { Badge, Button, Card, EmptyState, ErrorState, InlineError, Input, Loading, PageHeader, ShowMore, StatusBadge } from '../components/ui'
import { usePagedList } from '../hooks/usePagedList'
import { WebhookCard } from '../components/RepoAutomation'
import { useAuth } from '../hooks/useAuth'
import { api } from '../services/api'
import type { GitHubPull, Pull } from '../types/api'
import { timeAgo } from '../utils/format'

export default function PullRequests() {
  const { repoId } = useParams()
  const navigate = useNavigate()
  const repos = useRepositories()
  const [picked, setPicked] = useState<number | null>(null)
  const repo = repoId ? Number(repoId) : picked ?? repos.data?.[0]?.id ?? null
  const qc = useQueryClient()
  const { user } = useAuth()
  const selectedRepo = repos.data?.find((r) => r.id === repo)
  const isAdmin = ['owner', 'admin'].includes(user?.organizations.find((o) => o.id === selectedRepo?.organization_id)?.role ?? '')
  const [number, setNumber] = useState('')
  const imported = usePagedList<Pull>(['pulls', repo, 'paged'], `/api/repositories/${repo}/pulls`, { enabled: !!repo, refetchInterval: (items) => (items.some((p) => p.latest_review && ['queued', 'running'].includes(p.latest_review.status)) ? 2500 : false) })
  const github = useQuery({ queryKey: ['github-pulls', repo], queryFn: () => api.get<GitHubPull[]>(`/api/repositories/${repo}/github-pulls`), enabled: !!repo })
  const importPr = useMutation({
    mutationFn: (n: number) => api.post<Pull>(`/api/repositories/${repo}/pulls`, { number: n }),
    onSuccess: (pr) => { qc.invalidateQueries({ queryKey: ['pulls', repo] }); qc.invalidateQueries({ queryKey: ['github-pulls', repo] }); navigate(`/app/pulls/${pr.id}`) },
  })
  if (repos.isLoading) return <Loading />
  if (!repos.data?.length) return <><PageHeader title="Pull requests" /><NoRepositories /></>
  const current = repos.data.find((r) => r.id === repo)
  return (
    <>
      <PageHeader
        crumbs={current ? [{ label: 'Repositories', to: '/app/repositories' }, { label: current.full_name, to: `/app/repositories/${current.id}` }, { label: 'Pull requests' }] : undefined}
        title="Pull requests"
        subtitle="Import a pull request to run automated review and record reviewer decisions."
        actions={!repoId && <RepoPicker value={repo} onChange={setPicked} />}
      />
      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="Reviewed in CodeForge">
          {imported.isLoading ? <Loading /> : imported.error ? <ErrorState error={imported.error} /> : !imported.data?.length ? <EmptyState title="Nothing imported yet" description="Import an open pull request from GitHub to start a review." /> : (
            <ul className="-my-2 divide-y divide-slate-100 dark:divide-slate-800">
              {imported.data.map((p) => (
                <li key={p.id} className="py-2.5">
                  <Link to={`/app/pulls/${p.id}`} className="font-medium hover:underline">#{p.number} {p.title}</Link>
                  <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-slate-500">
                    <span>{p.head_ref} → {p.base_ref}</span>
                    <span className="text-emerald-600">+{p.additions}</span><span className="text-red-600">−{p.deletions}</span>
                    {p.latest_review ? <>
                      <StatusBadge status={p.latest_review.status} />
                      {p.latest_review.verdict && <StatusBadge status={p.latest_review.verdict} />}
                      <span>{p.latest_review.open_findings} open / {p.latest_review.total_findings} findings</span>
                    </> : <Badge>not reviewed</Badge>}
                  </div>
                </li>
              ))}
            </ul>
          )}
          {imported.data && <ShowMore shown={imported.data.length} total={imported.total} hasMore={!!imported.hasNextPage} loading={imported.isFetchingNextPage} onClick={() => imported.fetchNextPage()} />}
        </Card>
        <Card title="Open on GitHub" actions={<form className="flex gap-1" onSubmit={(e) => { e.preventDefault(); if (Number(number) > 0) importPr.mutate(Number(number)) }}><Input aria-label="Pull request number" placeholder="PR #" className="w-20" value={number} onChange={(e) => setNumber(e.target.value.replace(/\D/g, ''))} /><Button type="submit" variant="secondary" loading={importPr.isPending}>Import</Button></form>}>
          <InlineError error={importPr.error} />
          {github.isLoading ? <Loading /> : github.error ? <ErrorState error={github.error} /> : !github.data?.length ? <p className="text-sm text-slate-500">No open pull requests on GitHub. You can import a closed one by number.</p> : (
            <ul className="-my-2 divide-y divide-slate-100 dark:divide-slate-800">
              {github.data.map((p) => (
                <li key={p.number} className="flex items-center justify-between gap-2 py-2.5 text-sm">
                  <div className="min-w-0">
                    <p className="truncate">#{p.number} {p.title}</p>
                    <p className="text-xs text-slate-500">{p.user} · {p.head_ref} → {p.base_ref} · updated {timeAgo(p.updated_at)}</p>
                  </div>
                  {p.imported_id ? <Link className="text-sm text-brand-600 hover:underline" to={`/app/pulls/${p.imported_id}`}>Open</Link> : <Button variant="secondary" disabled={importPr.isPending} onClick={() => importPr.mutate(p.number)}>Import & review</Button>}
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
      {repo && isAdmin && <WebhookCard repoId={repo} fullName={selectedRepo?.full_name} />}
    </>
  )
}
