import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api } from '../services/api'
import { timeAgo } from '../utils/format'
import { Badge, Button, Card, InlineError, Input, Mono } from './ui'

interface Token { id: number; name: string; prefix: string; created_at: string; last_used_at: string | null; revoked: boolean }

function workflowSnippet(repoId: number) {
  return `- name: Upload test results to CodeForge
  if: always()
  run: |
    curl -fsS -X POST "$CODEFORGE_URL/api/repositories/${repoId}/test-runs/upload" \\
      -H "Authorization: Bearer $CODEFORGE_TOKEN" \\
      -F "junit=@junit.xml" -F "ref=\${{ github.ref_name }}" -F "commit_sha=\${{ github.sha }}"
  env:
    CODEFORGE_URL: ${window.location.origin}
    CODEFORGE_TOKEN: \${{ secrets.CODEFORGE_TOKEN }}`
}

/** Upload-only tokens for CI. Visible to repository admins; the secret is shown once. */
export function CiTokens({ repoId }: { repoId: number }) {
  const qc = useQueryClient()
  const key = ['tokens', repoId]
  const [name, setName] = useState('github-actions')
  const [created, setCreated] = useState<string | null>(null)
  const tokens = useQuery({ queryKey: key, queryFn: () => api.get<Token[]>(`/api/repositories/${repoId}/tokens`) })
  const create = useMutation({
    mutationFn: () => api.post<Token & { token: string }>(`/api/repositories/${repoId}/tokens`, { name }),
    onSuccess: (t) => { setCreated(t.token); qc.invalidateQueries({ queryKey: key }) },
  })
  const revoke = useMutation({ mutationFn: (id: number) => api.del(`/api/repositories/${repoId}/tokens/${id}`), onSuccess: () => qc.invalidateQueries({ queryKey: key }) })

  return (
    <Card title="CI upload tokens" className="lg:col-span-2">
      <p className="mb-3 text-sm text-slate-500">A token can only upload test results to this repository. Store it as a secret in your CI, never in code.</p>
      {created && (
        <div className="mb-4 space-y-2 rounded-md border border-emerald-200 bg-emerald-50 p-3 text-sm dark:border-emerald-900 dark:bg-emerald-950/40">
          <p className="font-medium">Copy this token now. It won't be shown again.</p>
          <div className="flex flex-wrap items-center gap-2">
            <Mono className="break-all">{created}</Mono>
            <Button variant="secondary" onClick={() => navigator.clipboard.writeText(created)}>Copy</Button>
          </div>
          <p>Add it as the <Mono>CODEFORGE_TOKEN</Mono> secret, then add this step after your tests:</p>
          <pre className="overflow-x-auto rounded bg-white p-2 text-xs dark:bg-slate-900">{workflowSnippet(repoId)}</pre>
          <Button variant="ghost" onClick={() => setCreated(null)}>Done</Button>
        </div>
      )}
      <form className="flex flex-wrap gap-2" onSubmit={(e) => { e.preventDefault(); create.mutate() }}>
        <Input aria-label="Token name" required maxLength={100} value={name} onChange={(e) => setName(e.target.value)} className="w-56" />
        <Button type="submit" variant="secondary" loading={create.isPending}>Create token</Button>
      </form>
      <InlineError error={create.error ?? revoke.error ?? tokens.error} />
      {(tokens.data ?? []).length > 0 && (
        <ul className="mt-3 divide-y divide-slate-100 text-sm dark:divide-slate-800">
          {tokens.data!.map((t) => (
            <li key={t.id} className="flex flex-wrap items-center gap-2 py-2">
              <span className="font-medium">{t.name}</span>
              <Mono>{t.prefix}…</Mono>
              <span className="text-xs text-slate-500">created {timeAgo(t.created_at)} · {t.last_used_at ? `last used ${timeAgo(t.last_used_at)}` : 'never used'}</span>
              <span className="ml-auto">
                {t.revoked ? <Badge>revoked</Badge> : <Button variant="secondary" onClick={() => { if (confirm(`Revoke ${t.name}? CI using it will stop uploading.`)) revoke.mutate(t.id) }}>Revoke</Button>}
              </span>
            </li>
          ))}
        </ul>
      )}
    </Card>
  )
}
