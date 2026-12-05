import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { usePagedList } from '../hooks/usePagedList'
import { api } from '../services/api'
import { timeAgo } from '../utils/format'
import { Badge, Button, Card, InlineError, Mono, ShowMore } from './ui'

interface Webhook { enabled: boolean; payload_url: string; secret: string | null; last_delivery_at: string | null; last_event: string | null }

function Copyable({ value }: { value: string }) {
  return (
    <span className="flex flex-wrap items-center gap-2">
      <Mono className="break-all">{value}</Mono>
      <Button variant="ghost" onClick={() => navigator.clipboard.writeText(value)}>Copy</Button>
    </span>
  )
}

/** GitHub webhook settings: new commits on a pull request trigger a fresh review. Admins only. */
export function WebhookCard({ repoId, fullName }: { repoId: number; fullName?: string }) {
  const qc = useQueryClient()
  const key = ['webhook', repoId]
  const [secret, setSecret] = useState<string | null>(null)
  const hook = useQuery({ queryKey: key, queryFn: () => api.get<Webhook>(`/api/repositories/${repoId}/webhook`) })
  const enable = useMutation({
    mutationFn: () => api.post<Webhook>(`/api/repositories/${repoId}/webhook`),
    onSuccess: (h) => { setSecret(h.secret); qc.setQueryData(key, h) },
  })
  const disable = useMutation({ mutationFn: () => api.del(`/api/repositories/${repoId}/webhook`), onSuccess: () => { setSecret(null); qc.invalidateQueries({ queryKey: key }) } })
  const h = hook.data
  return (
    <Card title="Automatic reviews" className="mt-6" actions={h && <Badge tone={h.enabled ? 'green' : 'gray'}>{h.enabled ? 'webhook on' : 'off'}</Badge>}>
      <p className="mb-3 text-sm text-slate-500">
        With a GitHub webhook, every pull request that is opened or receives new commits is imported and reviewed automatically.
      </p>
      <InlineError error={hook.error ?? enable.error ?? disable.error} />
      {h && secret && (
        <div className="mb-3 space-y-2 rounded-md border border-emerald-200 bg-emerald-50 p-3 text-sm dark:border-emerald-900 dark:bg-emerald-950/40">
          <p className="font-medium">Add the webhook on GitHub. The secret won't be shown again.</p>
          <ol className="list-decimal space-y-1.5 pl-5">
            <li>Open <a className="text-brand-600 hover:underline" href={`https://github.com/${fullName ?? ''}/settings/hooks/new`} target="_blank" rel="noreferrer">Settings → Webhooks → Add webhook</a> on GitHub.</li>
            <li>Payload URL: <Copyable value={h.payload_url} /></li>
            <li>Content type: <Mono>application/json</Mono></li>
            <li>Secret: <Copyable value={secret} /></li>
            <li>Events: choose "Let me select individual events" and tick <b>Pull requests</b>.</li>
          </ol>
          <Button variant="ghost" onClick={() => setSecret(null)}>Done</Button>
        </div>
      )}
      {h && (
        <div className="flex flex-wrap items-center gap-2 text-sm">
          {h.enabled && <span className="text-slate-500">{h.last_delivery_at ? <>Last delivery {timeAgo(h.last_delivery_at)} (<Mono>{h.last_event}</Mono>)</> : 'No deliveries yet.'}</span>}
          <span className="ml-auto flex gap-2">
            {h.enabled ? <>
              <Button variant="secondary" loading={enable.isPending} onClick={() => { if (confirm('Rotate the secret? The current GitHub webhook stops working until you paste the new one.')) enable.mutate() }}>Rotate secret</Button>
              <Button variant="secondary" loading={disable.isPending} onClick={() => { if (confirm('Turn off automatic reviews?')) disable.mutate() }}>Turn off</Button>
            </> : <Button loading={enable.isPending} onClick={() => enable.mutate()}>Set up webhook</Button>}
          </span>
        </div>
      )}
    </Card>
  )
}

interface Deployment { id: number; environment: string; status: 'success' | 'failure'; commit_sha: string | null; ref: string | null; description: string | null; deployed_at: string; reported_with: string }

/** Deployments reported by CI. Marking one as failed feeds the change failure rate. */
export function DeploymentsCard({ repoId, canEdit }: { repoId: number; canEdit: boolean }) {
  const qc = useQueryClient()
  const list = usePagedList<Deployment>(['deployments', repoId, 'paged'], `/api/repositories/${repoId}/deployments`, { pageSize: 10 })
  const mark = useMutation({
    mutationFn: (d: Deployment) => api.patch<Deployment>(`/api/deployments/${d.id}`, { status: d.status === 'failure' ? 'success' : 'failure' }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['deployments', repoId] }); qc.invalidateQueries({ queryKey: ['analytics'] }) },
  })
  return (
    <Card title="Deployments" className="mt-6">
      <p className="mb-3 text-sm text-slate-500">
        Report each deploy from CI with a CI upload token. Production deployments marked as failed (incident, rollback or hotfix) give the change failure rate on the Analytics page.
      </p>
      <pre className="mb-3 overflow-x-auto rounded bg-slate-50 p-2 text-xs dark:bg-slate-800/60">{`curl -fsS -X POST "$CODEFORGE_URL/api/repositories/${repoId}/deployments" \\
  -H "Authorization: Bearer $CODEFORGE_TOKEN" -H "Content-Type: application/json" \\
  -d '{"status": "success", "environment": "production", "commit_sha": "'"$GITHUB_SHA"'"}'`}</pre>
      <InlineError error={list.error ?? mark.error} />
      {list.data && list.data.length === 0 && <p className="text-sm text-slate-500">No deployments reported yet.</p>}
      {list.data && list.data.length > 0 && (
        <ul className="divide-y divide-slate-100 text-sm dark:divide-slate-800">
          {list.data.map((d) => (
            <li key={d.id} className="flex flex-wrap items-center gap-2 py-2">
              <Badge tone={d.status === 'failure' ? 'red' : 'green'}>{d.status === 'failure' ? 'failed' : 'ok'}</Badge>
              <span className="font-medium">{d.environment}</span>
              {d.commit_sha && <Mono>{d.commit_sha.slice(0, 7)}</Mono>}
              {d.ref && <span className="text-slate-500">{d.ref}</span>}
              <span className="text-xs text-slate-500">{timeAgo(d.deployed_at)} · {d.reported_with}</span>
              {canEdit && (
                <Button variant="ghost" className="ml-auto" disabled={mark.isPending} onClick={() => mark.mutate(d)}>
                  {d.status === 'failure' ? 'Mark as OK' : 'Mark as failed'}
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
      {list.data && <ShowMore shown={list.data.length} total={list.total} hasMore={!!list.hasNextPage} loading={list.isFetchingNextPage} onClick={() => list.fetchNextPage()} />}
    </Card>
  )
}
