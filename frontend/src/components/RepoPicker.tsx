import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { api } from '../services/api'
import type { Repository } from '../types/api'
import { EmptyState, Select } from './ui'

export function useRepositories() {
  return useQuery({ queryKey: ['repositories'], queryFn: () => api.get<Repository[]>('/api/repositories') })
}

export function NoRepositories() {
  return (
    <EmptyState
      title="No repositories connected"
      description="Connect a GitHub repository to use this module."
      action={<Link to="/app/repositories" className="rounded-md bg-brand-600 px-3 py-1.5 text-sm font-medium text-white">Connect a repository</Link>}
    />
  )
}

export function RepoPicker({ value, onChange, allowAll }: { value: number | null; onChange: (id: number | null) => void; allowAll?: boolean }) {
  const { data } = useRepositories()
  return (
    <Select aria-label="Repository" className="w-auto min-w-56" value={value ?? ''} onChange={(e) => onChange(e.target.value ? Number(e.target.value) : null)}>
      {allowAll ? <option value="">All repositories</option> : <option value="" disabled>Select a repository…</option>}
      {(data ?? []).map((r) => (
        <option key={r.id} value={r.id}>
          {r.full_name}
        </option>
      ))}
    </Select>
  )
}
