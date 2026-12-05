import { useState } from 'react'
import { Link } from 'react-router-dom'
import { NoRepositories, RepoPicker, useRepositories } from '../components/RepoPicker'
import { Card, EmptyState, ErrorState, Loading, PageHeader, ShowMore, StatusBadge } from '../components/ui'
import { usePagedList } from '../hooks/usePagedList'
import type { Investigation } from '../types/api'
import { timeAgo } from '../utils/format'

export default function Investigations() {
  const repos = useRepositories()
  const [picked, setPicked] = useState<number | null>(null)
  const repo = picked ?? repos.data?.[0]?.id ?? null
  const list = usePagedList<Investigation>(['investigations', repo, 'paged'], `/api/repositories/${repo}/investigations`, { enabled: !!repo })
  if (repos.isLoading) return <Loading />
  if (!repos.data?.length) return <><PageHeader title="Debugging" /><NoRepositories /></>
  return (
    <>
      <PageHeader title="Debugging investigations" subtitle="Observed failures, suspected causes with evidence, and human-confirmed root causes." actions={<RepoPicker value={repo} onChange={setPicked} />} />
      <Card>
        {list.isLoading ? <Loading /> : list.error ? <ErrorState error={list.error} /> : !list.data?.length ? (
          <EmptyState title="No investigations" description="Start one from a test run with failures or from a regression report." action={<Link className="text-sm text-brand-600 hover:underline" to={`/app/repositories/${repo}/testing`}>Go to testing</Link>} />
        ) : (
          <ul className="-my-2 divide-y divide-slate-100 dark:divide-slate-800">
            {list.data.map((i) => (
              <li key={i.id} className="flex flex-wrap items-center justify-between gap-2 py-2.5 text-sm">
                <Link className="font-medium hover:underline" to={`/app/investigations/${i.id}`}>{i.title}</Link>
                <span className="flex items-center gap-2 text-xs text-slate-500">
                  {i.failure_groups.length} failure group(s) · {i.suspected_causes.length} suspect(s) <StatusBadge status={i.status} /> {timeAgo(i.created_at)}
                </span>
              </li>
            ))}
          </ul>
        )}
        {list.data && <ShowMore shown={list.data.length} total={list.total} hasMore={!!list.hasNextPage} loading={list.isFetchingNextPage} onClick={() => list.fetchNextPage()} />}
      </Card>
    </>
  )
}
