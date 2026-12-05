import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { Badge, Button, Card, Field, InlineError, Input, PageHeader, Select } from '../components/ui'
import { useAuth } from '../hooks/useAuth'
import { api, githubLoginUrl } from '../services/api'
import type { Member, Org } from '../types/api'

function OrgMembers({ org, me, onLeft }: { org: Org; me: number; onLeft: () => void }) {
  const qc = useQueryClient()
  const [email, setEmail] = useState('')
  const [role, setRole] = useState('member')
  const key = ['members', org.id]
  const refresh = () => qc.invalidateQueries({ queryKey: key })
  const members = useQuery({ queryKey: key, queryFn: () => api.get<Member[]>(`/api/organizations/${org.id}/members`) })
  const add = useMutation({ mutationFn: () => api.post(`/api/organizations/${org.id}/members`, { email, role }), onSuccess: () => { setEmail(''); refresh() } })
  const changeRole = useMutation({ mutationFn: (v: { id: number; role: string }) => api.patch(`/api/organizations/${org.id}/members/${v.id}`, { role: v.role }), onSuccess: refresh })
  const remove = useMutation({
    mutationFn: (id: number) => api.del(`/api/organizations/${org.id}/members/${id}`),
    onSuccess: (_d, id) => (id === me ? onLeft() : refresh()),
  })
  const isOwner = org.role === 'owner'
  const canManage = !org.is_personal && (isOwner || org.role === 'admin')
  return (
    <div className="rounded-md border border-slate-200 p-3 dark:border-slate-800">
      <p className="font-medium">{org.name} {org.is_personal && <Badge>personal</Badge>} <Badge tone="violet">{org.role}</Badge></p>
      <ul className="mt-2 divide-y divide-slate-100 text-sm dark:divide-slate-800">
        {(members.data ?? []).map((m) => {
          const editable = canManage && m.user_id !== me && (isOwner || m.role !== 'owner')
          return (
            <li key={m.user_id} className="flex flex-wrap items-center gap-2 py-1.5">
              <span className="min-w-0 flex-1">{m.display_name} <span className="text-slate-500">{m.email}</span></span>
              {editable ? (
                <>
                  <Select aria-label={`Role for ${m.display_name}`} className="w-28" value={m.role} onChange={(e) => changeRole.mutate({ id: m.user_id, role: e.target.value })}>
                    <option value="viewer">viewer</option><option value="member">member</option><option value="admin">admin</option>{isOwner && <option value="owner">owner</option>}
                  </Select>
                  <Button variant="secondary" onClick={() => { if (confirm(`Remove ${m.display_name} from ${org.name}?`)) remove.mutate(m.user_id) }}>Remove</Button>
                </>
              ) : <Badge>{m.role}</Badge>}
              {m.user_id === me && !org.is_personal && <Button variant="secondary" onClick={() => { if (confirm(`Leave ${org.name}?`)) remove.mutate(me) }}>Leave</Button>}
            </li>
          )
        })}
      </ul>
      {canManage && (
        <form className="mt-3 flex flex-wrap gap-2" onSubmit={(e) => { e.preventDefault(); add.mutate() }}>
          <Input aria-label="Member email" type="email" required placeholder="teammate@example.com" value={email} onChange={(e) => setEmail(e.target.value)} className="w-64" />
          <Select aria-label="Role" className="w-32" value={role} onChange={(e) => setRole(e.target.value)}><option value="viewer">viewer</option><option value="member">member</option><option value="admin">admin</option></Select>
          <Button type="submit" variant="secondary" loading={add.isPending}>Add member</Button>
        </form>
      )}
      <InlineError error={add.error ?? changeRole.error ?? remove.error} />
    </div>
  )
}

function YourData({ hasPassword }: { hasPassword: boolean }) {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const [password, setPassword] = useState('')
  const [confirmText, setConfirmText] = useState('')
  const exportData = useMutation({
    mutationFn: () => api.get<unknown>('/api/auth/me/export'),
    onSuccess: (data) => {
      const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }))
      const a = document.createElement('a')
      a.href = url
      a.download = 'codeforge-export.json'
      a.click()
      URL.revokeObjectURL(url)
    },
  })
  const remove = useMutation({
    mutationFn: () => api.del('/api/auth/me', { password: password || undefined, confirm: confirmText }),
    onSuccess: () => { qc.clear(); navigate('/', { replace: true }) },
  })
  return (
    <Card title="Your data" className="lg:col-span-2">
      <div className="grid gap-6 md:grid-cols-2">
        <div className="space-y-2 text-sm">
          <p className="font-medium">Export</p>
          <p className="text-slate-500">Download your profile, organizations, review comments, decisions, task history and security log as JSON.</p>
          <Button variant="secondary" loading={exportData.isPending} onClick={() => exportData.mutate()}>Download my data</Button>
          <InlineError error={exportData.error} />
        </div>
        <form className="space-y-2 text-sm" onSubmit={(e) => { e.preventDefault(); remove.mutate() }}>
          <p className="font-medium text-red-700 dark:text-red-400">Delete account</p>
          <p className="text-slate-500">Removes your account, personal workspace and organizations only you belong to. This can't be undone. Your work in shared organizations stays, without your name.</p>
          {hasPassword && <Field label="Password">{(id) => <Input id={id} type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />}</Field>}
          <Field label="Type DELETE to confirm">{(id) => <Input id={id} required value={confirmText} onChange={(e) => setConfirmText(e.target.value)} />}</Field>
          <InlineError error={remove.error} />
          <Button type="submit" variant="danger" loading={remove.isPending} disabled={confirmText !== 'DELETE'}>Delete my account</Button>
        </form>
      </div>
    </Card>
  )
}

export default function Settings() {
  const { user, refresh } = useAuth()
  const [params] = useSearchParams()
  const [name, setName] = useState(user?.display_name ?? '')
  const [pw, setPw] = useState({ current_password: '', new_password: '' })
  const [orgName, setOrgName] = useState('')
  const profile = useMutation({ mutationFn: () => api.patch('/api/auth/me', { display_name: name }), onSuccess: refresh })
  const password = useMutation({ mutationFn: () => api.post('/api/auth/me/password', pw), onSuccess: () => { setPw({ current_password: '', new_password: '' }); refresh() } })
  const disconnect = useMutation({ mutationFn: () => api.del('/api/auth/github'), onSuccess: refresh })
  const createOrg = useMutation({ mutationFn: () => api.post('/api/organizations', { name: orgName }), onSuccess: () => { setOrgName(''); refresh() } })
  if (!user) return null
  return (
    <>
      <PageHeader title="Settings" subtitle="Profile, GitHub connection, security and organizations." />
      {params.get('error') === 'github_linked_elsewhere' && <p role="alert" className="mb-4 rounded-md bg-red-50 p-3 text-sm text-red-800 dark:bg-red-950/40 dark:text-red-300">That GitHub account is already linked to another CodeForge user.</p>}
      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="Profile">
          <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); profile.mutate() }}>
            <Field label="Display name">{(id) => <Input id={id} required maxLength={120} value={name} onChange={(e) => setName(e.target.value)} />}</Field>
            <p className="text-sm text-slate-500">Email: {user.email}</p>
            <InlineError error={profile.error} />
            <Button type="submit" loading={profile.isPending}>Save</Button>
            {profile.isSuccess && <span className="ml-2 text-sm text-emerald-600">Saved</span>}
          </form>
        </Card>
        <Card title="GitHub">
          {user.github_login ? (
            <div className="space-y-3 text-sm">
              <p>Connected as <span className="font-medium">@{user.github_login}</span>. CodeForge reads repository contents and pull requests using this authorization; the token is stored encrypted.</p>
              <Button variant="secondary" loading={disconnect.isPending} onClick={() => disconnect.mutate()}>Disconnect GitHub</Button>
              <InlineError error={disconnect.error} />
            </div>
          ) : user.github_oauth_enabled ? (
            <div className="space-y-3 text-sm">
              <p>Connect GitHub to list your repositories and analyze private ones. Public repositories work without it.</p>
              <a href={githubLoginUrl} className="inline-block rounded-md bg-slate-900 px-3 py-1.5 font-medium text-white dark:bg-slate-100 dark:text-slate-900">Connect GitHub</a>
            </div>
          ) : <p className="text-sm text-slate-500">GitHub OAuth is not configured on this server. Public repositories can still be connected by name.</p>}
        </Card>
        <Card title={user.has_password ? 'Change password' : 'Set a password'}>
          <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); password.mutate() }}>
            {user.has_password && <Field label="Current password">{(id) => <Input id={id} type="password" autoComplete="current-password" required value={pw.current_password} onChange={(e) => setPw({ ...pw, current_password: e.target.value })} />}</Field>}
            <Field label="New password" hint="At least 10 characters.">{(id) => <Input id={id} type="password" autoComplete="new-password" minLength={10} required value={pw.new_password} onChange={(e) => setPw({ ...pw, new_password: e.target.value })} />}</Field>
            <InlineError error={password.error} />
            <Button type="submit" loading={password.isPending}>Update password</Button>
            {password.isSuccess && <span className="ml-2 text-sm text-emerald-600">Password updated</span>}
          </form>
        </Card>
        <Card title="Organizations">
          <div className="space-y-3">
            {user.organizations.map((o) => <OrgMembers key={o.id} org={o} me={user.id} onLeft={refresh} />)}
            <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); createOrg.mutate() }}>
              <Input aria-label="New organization name" placeholder="New organization name" minLength={2} required value={orgName} onChange={(e) => setOrgName(e.target.value)} />
              <Button type="submit" variant="secondary" loading={createOrg.isPending}>Create</Button>
            </form>
            <InlineError error={createOrg.error} />
          </div>
        </Card>
        <YourData hasPassword={user.has_password} />
      </div>
    </>
  )
}
