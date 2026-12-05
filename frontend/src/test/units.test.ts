import { afterEach, describe, expect, it, vi } from 'vitest'
import { startsNewHunk, toSideBySide } from '../components/DiffView'
import { ApiError, request } from '../services/api'
import type { DiffLine } from '../types/api'
import { pct, safeNext, shortSha, timeAgo } from '../utils/format'

const l = (kind: DiffLine['kind'], o: number | null, n: number | null, text: string = kind): DiffLine => ({ kind, old_line: o, new_line: n, text })

describe('toSideBySide', () => {
  it('pairs deletions with additions and keeps context on both sides', () => {
    const rows = toSideBySide([l('ctx', 1, 1), l('del', 2, null, 'old'), l('add', null, 2, 'new'), l('add', null, 3, 'extra'), l('ctx', 3, 4)])
    expect(rows).toHaveLength(4)
    expect(rows[1].left?.text).toBe('old')
    expect(rows[1].right?.text).toBe('new')
    expect(rows[2].left).toBeNull()
    expect(rows[2].right?.text).toBe('extra')
    expect(rows[3].left).toBe(rows[3].right)
  })
})

it('marks gaps between hunks', () => {
  const rows = toSideBySide([l('ctx', 8, 9), l('ctx', 35, 36), l('del', 36, null), l('add', null, 37), l('add', null, 38)])
  expect(rows.map((_, i) => startsNewHunk(rows, i))).toEqual([false, true, false, false])
})

describe('format helpers', () => {
  it('rejects open redirects', () => {
    expect(safeNext('/app/tasks')).toBe('/app/tasks')
    expect(safeNext('//evil.com')).toBe('/app')
    expect(safeNext('/\\evil.com')).toBe('/app')
    expect(safeNext('https://evil.com')).toBe('/app')
    expect(safeNext(null)).toBe('/app')
  })
  it('formats values and never invents percentages from empty samples', () => {
    expect(pct(1, 4)).toBe('25.0%')
    expect(pct(0, 0)).toBe('—')
    expect(shortSha('abcdef1234')).toBe('abcdef1')
    expect(timeAgo(null)).toBe('—')
    expect(timeAgo(new Date(Date.now() - 2 * 3600_000).toISOString())).toBe('2 hours ago')
  })
})

describe('api client', () => {
  afterEach(() => vi.unstubAllGlobals())
  it('sends credentials and the CSRF header', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ ok: true }), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    await request('POST', '/api/x', { a: 1 }, { q: 'v', empty: '' })
    const [url, init] = fetchMock.mock.calls[0]
    expect(String(url)).toMatch(/\/api\/x\?q=v$/)
    expect(init.credentials).toBe('include')
    expect(init.headers['X-CodeForge-CSRF']).toBe('1')
  })
  it('turns FastAPI errors into readable ApiErrors', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: [{ loc: ['body', 'email'], msg: 'invalid' }] }), { status: 422 })))
    const err = (await request('POST', '/api/x', {}).catch((e: unknown) => e)) as ApiError
    expect(err).toBeInstanceOf(ApiError)
    expect(err.status).toBe(422)
    expect(err.message).toBe('email: invalid')
  })
  it('reports network failures honestly', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('fail')))
    const err = (await request('GET', '/api/x').catch((e: unknown) => e)) as ApiError
    expect(err.status).toBe(0)
  })
})
