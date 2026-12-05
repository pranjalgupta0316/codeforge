/**
 * API client. The session lives in an HttpOnly cookie (never readable from JS), so
 * requests are sent with credentials and a CSRF header on every call.
 */
const BASE = (import.meta.env.VITE_API_URL as string | undefined)?.replace(/\/$/, '') ?? ''

export class ApiError extends Error {
  status: number
  detail: unknown
  constructor(status: number, message: string, detail?: unknown) {
    super(message)
    this.status = status
    this.detail = detail
  }
}

function messageFrom(detail: unknown, fallback: string): string {
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    // FastAPI validation errors
    return detail
      .map((d: { loc?: unknown[]; msg?: string }) => `${(d.loc ?? []).slice(1).join('.')}: ${d.msg ?? ''}`.replace(/^: /, ''))
      .join('; ')
  }
  return fallback
}

type Body = Record<string, unknown> | unknown[] | FormData | undefined

type Query = Record<string, string | number | boolean | undefined | null>

async function send<T>(method: string, path: string, body?: Body, query?: Query): Promise<{ data: T; headers: Headers }> {
  const url = new URL(BASE + path, window.location.origin)
  for (const [k, v] of Object.entries(query ?? {})) if (v !== undefined && v !== null && v !== '') url.searchParams.set(k, String(v))
  const headers: Record<string, string> = { 'X-CodeForge-CSRF': '1' }
  let payload: BodyInit | undefined
  if (body instanceof FormData) payload = body
  else if (body !== undefined) {
    headers['Content-Type'] = 'application/json'
    payload = JSON.stringify(body)
  }
  let resp: Response
  try {
    resp = await fetch(url, { method, headers, body: payload, credentials: 'include' })
  } catch {
    throw new ApiError(0, 'Cannot reach the CodeForge API. Check your connection and try again.')
  }
  if (resp.status === 204) return { data: undefined as T, headers: resp.headers }
  const text = await resp.text()
  let data: unknown = undefined
  try {
    data = text ? JSON.parse(text) : undefined
  } catch {
    data = text
  }
  if (!resp.ok) {
    const detail = (data as { detail?: unknown } | undefined)?.detail ?? data
    throw new ApiError(resp.status, messageFrom(detail, `Request failed (${resp.status})`), detail)
  }
  return { data: data as T, headers: resp.headers }
}

export async function request<T>(method: string, path: string, body?: Body, query?: Query): Promise<T> {
  return (await send<T>(method, path, body, query)).data
}

/** One page of a list endpoint; `total` comes from the X-Total-Count header. */
export interface Paged<T> { items: T[]; total: number }

async function getPage<T>(path: string, query?: Query): Promise<Paged<T>> {
  const { data, headers } = await send<T[]>('GET', path, undefined, query)
  const total = Number(headers.get('X-Total-Count'))
  return { items: data, total: Number.isFinite(total) && headers.has('X-Total-Count') ? total : data.length }
}

export const api = {
  get: <T,>(path: string, query?: Query) => request<T>('GET', path, undefined, query),
  getPage,
  post: <T,>(path: string, body?: Body) => request<T>('POST', path, body ?? {}),
  patch: <T,>(path: string, body: Body) => request<T>('PATCH', path, body),
  del: <T,>(path: string, body?: Body) => request<T>('DELETE', path, body),
}

export const githubLoginUrl = `${BASE}/api/auth/github/login`
