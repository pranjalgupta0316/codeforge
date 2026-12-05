import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'
import { AuthProvider } from '../hooks/useAuth'
import { LoginPage } from '../pages/Auth'

afterEach(() => vi.unstubAllGlobals())

function renderLogin(fetchImpl: (url: string, init: RequestInit) => Promise<Response>) {
  vi.stubGlobal('fetch', vi.fn((url: URL | string, init: RequestInit) => fetchImpl(String(url), init)))
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/login?next=/app/tasks']}>
        <AuthProvider>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route path="/app/tasks" element={<p>tasks page</p>} />
          </Routes>
        </AuthProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const json = (status: number, body: unknown) => Promise.resolve(new Response(JSON.stringify(body), { status }))
const ME = { id: 1, email: 'a@b.co', display_name: 'A', github_login: null, has_password: true, github_oauth_enabled: false, organizations: [] }

it('shows the server error on bad credentials', async () => {
  renderLogin((url) => (url.includes('/api/auth/me') ? json(401, { detail: 'Not authenticated' }) : json(401, { detail: 'Invalid email or password' })))
  await userEvent.type(await screen.findByLabelText('Email'), 'a@b.co')
  await userEvent.type(screen.getByLabelText('Password'), 'wrong-password')
  await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
  expect(await screen.findByText('Invalid email or password')).toBeInTheDocument()
})

it('redirects to the requested in-app page after signing in', async () => {
  renderLogin((url) => (url.includes('/api/auth/me') ? json(401, { detail: 'Not authenticated' }) : json(200, ME)))
  await userEvent.type(await screen.findByLabelText('Email'), 'a@b.co')
  await userEvent.type(screen.getByLabelText('Password'), 'correct-password')
  await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
  expect(await screen.findByText('tasks page')).toBeInTheDocument()
})
