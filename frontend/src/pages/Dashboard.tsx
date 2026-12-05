import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { Card, EmptyState, ErrorState, Loading, PageHeader, Stat, StatusBadge } from '../components/ui'
import { useAuth } from '../hooks/useAuth'
import { api } from '../services/api'
import type { Dashboard as DashboardData } from '../types/api'
import { timeAgo } from '../utils/format'

export default function Dashboard() {
  const { user } = useAuth()
  const { data, isLoading, error, refetch } = useQuery({ queryKey: ['dashboard'], queryFn: () => api.get<DashboardData>('/api/dashboard') })
  if (isLoading) return <Loading />
  if (error || !data) return <ErrorState error={error} onRetry={refetch} />
  const c = data.counts
  return (
    <>
      <PageHeader title={`Welcome, ${user?.display_name}`} subtitle="What needs your attention across connected repositories." />
      {c.repositories === 0 ? (
        <EmptyState
          title="Start by connecting a repository"
          description="CodeForge analyzes structure, reviews pull requests and tracks test results for repositories you connect. Public repositories work without linking GitHub."
          action={<Link to="/app/repositories" className="rounded-md bg-brand-600 px-3 py-1.5 text-sm font-medium text-white">Connect a repository</Link>}
        />
      ) : (
        <div className="space-y-6">
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-6">
            <Stat label="Repositories" value={c.repositories} to="/app/repositories" />
            <Stat label="Projects" value={c.projects} to="/app/tasks" />
            <Stat label="Open tasks" value={c.open_tasks} to="/app/tasks" />
            <Stat label="Pull requests" value={c.pull_requests} to="/app/reviews" />
            <Stat label="Awaiting verdict" value={c.reviews_awaiting_verdict} to="/app/reviews" />
            <Stat label="Open investigations" value={c.open_investigations} to="/app/investigations" />
          </div>
          <div className="grid gap-6 lg:grid-cols-3">
            <Card title="Assigned to me">
              {data.my_tasks.length === 0 ? <p className="text-sm text-slate-500">No open tasks assigned to you.</p> : (
                <ul className="space-y-2">
                  {data.my_tasks.map((t) => (
                    <li key={t.id} className="flex items-center justify-between gap-2 text-sm">
                      <Link className="truncate hover:underline" to={`/app/tasks/${t.project_id}?task=${t.id}`}>{t.title}</Link>
                      <StatusBadge status={t.status} />
                    </li>
                  ))}
                </ul>
              )}
            </Card>
            <Card title="Reviews awaiting a verdict">
              {data.pending_reviews.length === 0 ? <p className="text-sm text-slate-500">No completed reviews are waiting for a decision.</p> : (
                <ul className="space-y-2">
                  {data.pending_reviews.map((r) => (
                    <li key={r.id} className="flex items-center justify-between gap-2 text-sm">
                      <Link className="truncate hover:underline" to={`/app/reviews/${r.id}`}>#{r.number} {r.title}</Link>
                      <span className="text-xs text-slate-500">{r.findings} findings</span>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
            <Card title="Recent test runs">
              {data.recent_runs.length === 0 ? <p className="text-sm text-slate-500">No test runs recorded yet.</p> : (
                <ul className="space-y-2">
                  {data.recent_runs.map((r) => (
                    <li key={r.id} className="flex items-center justify-between gap-2 text-sm">
                      <Link className="truncate hover:underline" to={`/app/test-runs/${r.id}`}>Run #{r.id} · {r.ref}</Link>
                      <span className="flex items-center gap-2 text-xs text-slate-500">
                        {r.status === 'completed' ? `${r.passed}/${r.total} passed` : <StatusBadge status={r.status} />}
                        <span>{timeAgo(r.created_at)}</span>
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          </div>
        </div>
      )}
    </>
  )
}
