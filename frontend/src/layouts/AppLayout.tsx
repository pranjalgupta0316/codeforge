import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, NavLink, Outlet, useNavigate } from 'react-router-dom'
import { cx } from '../components/ui'
import { useAuth } from '../hooks/useAuth'
import { useTheme } from '../hooks/useTheme'
import { api } from '../services/api'
import type { Notification } from '../types/api'
import { timeAgo } from '../utils/format'

/** Shown when the server runs without a durable database (demo hosting), so nobody mistakes it for safe storage. */
function DemoStorageBanner() {
  const health = useQuery({ queryKey: ['health'], queryFn: () => api.get<{ ephemeral_storage?: boolean }>('/api/health'), staleTime: Infinity, retry: false })
  if (!health.data?.ephemeral_storage) return null
  return (
    <div role="status" className="border-b border-amber-200 bg-amber-50 px-4 py-2 text-center text-sm text-amber-900 dark:border-amber-900 dark:bg-amber-950/40 dark:text-amber-200">
      Demo instance: data is stored temporarily and is erased when the server restarts. Do not store anything you need to keep.
    </div>
  )
}

const NAV = [
  { to: '/app', label: 'Dashboard', end: true },
  { to: '/app/repositories', label: 'Repositories' },
  { to: '/app/tasks', label: 'Tasks' },
  { to: '/app/reviews', label: 'Pull requests' },
  { to: '/app/testing', label: 'Testing' },
  { to: '/app/investigations', label: 'Debugging' },
  { to: '/app/analytics', label: 'Analytics' },
  { to: '/app/settings', label: 'Settings' },
]

export function Logo() {
  return (
    <Link to="/" className="flex items-center gap-2 font-semibold">
      <img src="/favicon.svg" alt="" className="h-6 w-6" />
      CodeForge
    </Link>
  )
}

function Notifications() {
  const [open, setOpen] = useState(false)
  const qc = useQueryClient()
  const { data } = useQuery({ queryKey: ['notifications'], queryFn: () => api.get<Notification[]>('/api/auth/notifications'), refetchInterval: 30_000 })
  const markRead = useMutation({ mutationFn: () => api.post('/api/auth/notifications/read'), onSuccess: () => qc.invalidateQueries({ queryKey: ['notifications'] }) })
  const unread = (data ?? []).filter((n) => !n.read_at).length
  return (
    <div className="relative">
      <button
        aria-label={`Notifications${unread ? `, ${unread} unread` : ''}`}
        className="relative rounded-md p-2 text-slate-500 hover:bg-slate-100 dark:hover:bg-slate-800"
        onClick={() => {
          setOpen((o) => !o)
          if (unread) markRead.mutate()
        }}
      >
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
          <path d="M6 8a6 6 0 1 1 12 0c0 7 3 9 3 9H3s3-2 3-9M10.3 21a1.94 1.94 0 0 0 3.4 0" />
        </svg>
        {unread > 0 && <span className="absolute top-1 right-1 h-2 w-2 rounded-full bg-red-500" />}
      </button>
      {open && (
        <div className="absolute right-0 z-40 mt-2 w-80 rounded-lg border border-slate-200 bg-white shadow-lg dark:border-slate-800 dark:bg-slate-900">
          <p className="border-b border-slate-200 px-3 py-2 text-sm font-semibold dark:border-slate-800">Notifications</p>
          <ul className="max-h-80 overflow-y-auto">
            {(data ?? []).length === 0 && <li className="px-3 py-4 text-sm text-slate-500">Nothing yet. Job results will appear here.</li>}
            {(data ?? []).map((n) => (
              <li key={n.id} className="border-b border-slate-100 px-3 py-2 text-sm last:border-0 dark:border-slate-800">
                {n.link ? <Link to={n.link} onClick={() => setOpen(false)} className="hover:underline">{n.message}</Link> : n.message}
                <p className="text-xs text-slate-500">{timeAgo(n.created_at)}</p>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}

export default function AppLayout() {
  const { user, logout } = useAuth()
  const [theme, toggleTheme] = useTheme()
  const [menuOpen, setMenuOpen] = useState(false)
  const navigate = useNavigate()

  const nav = (
    <nav aria-label="Main" className="flex flex-col gap-0.5 p-3">
      {NAV.map((item) => (
        <NavLink
          key={item.to}
          to={item.to}
          end={item.end}
          onClick={() => setMenuOpen(false)}
          className={({ isActive }) => cx('rounded-md px-3 py-1.5 text-sm', isActive ? 'bg-brand-50 font-medium text-brand-700 dark:bg-brand-950/60 dark:text-brand-300' : 'text-slate-600 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-slate-800')}
        >
          {item.label}
        </NavLink>
      ))}
    </nav>
  )

  return (
    <div className="flex min-h-screen">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:z-50 focus:bg-white focus:p-2">
        Skip to content
      </a>
      <aside className="hidden w-56 shrink-0 border-r border-slate-200 bg-white md:block dark:border-slate-800 dark:bg-slate-900">
        <div className="flex h-14 items-center border-b border-slate-200 px-4 dark:border-slate-800">
          <Logo />
        </div>
        {nav}
      </aside>
      {menuOpen && (
        <div className="fixed inset-0 z-40 bg-black/40 md:hidden" onClick={() => setMenuOpen(false)}>
          <aside className="h-full w-64 bg-white dark:bg-slate-900" onClick={(e) => e.stopPropagation()}>
            <div className="flex h-14 items-center border-b border-slate-200 px-4 dark:border-slate-800">
              <Logo />
            </div>
            {nav}
          </aside>
        </div>
      )}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 items-center justify-between gap-2 border-b border-slate-200 bg-white px-4 dark:border-slate-800 dark:bg-slate-900">
          <button aria-label="Open navigation" className="rounded-md p-2 md:hidden" onClick={() => setMenuOpen(true)}>
            ☰
          </button>
          <div className="flex-1" />
          <button aria-label={`Switch to ${theme === 'dark' ? 'light' : 'dark'} theme`} className="rounded-md p-2 text-slate-500 hover:bg-slate-100 dark:hover:bg-slate-800" onClick={toggleTheme}>
            {theme === 'dark' ? '☀' : '☾'}
          </button>
          <Notifications />
          <div className="flex items-center gap-2 pl-2 text-sm">
            {user?.avatar_url ? <img src={user.avatar_url} alt="" className="h-7 w-7 rounded-full" /> : <span className="flex h-7 w-7 items-center justify-center rounded-full bg-brand-600 text-xs font-semibold text-white">{user?.display_name.slice(0, 1).toUpperCase()}</span>}
            <span className="hidden sm:inline">{user?.display_name}</span>
            <button
              className="rounded-md px-2 py-1 text-slate-500 hover:bg-slate-100 dark:hover:bg-slate-800"
              onClick={async () => {
                await logout()
                navigate('/login')
              }}
            >
              Sign out
            </button>
          </div>
        </header>
        <DemoStorageBanner />
        <main id="main" className="mx-auto w-full max-w-7xl flex-1 p-4 sm:p-6">
          <Outlet />
        </main>
      </div>
    </div>
  )
}
