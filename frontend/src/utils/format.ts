export function timeAgo(iso: string | null | undefined): string {
  if (!iso) return '—'
  const then = new Date(iso.endsWith('Z') || /[+-]\d\d:\d\d$/.test(iso) ? iso : iso + 'Z').getTime()
  const seconds = Math.round((Date.now() - then) / 1000)
  if (seconds < 60) return 'just now'
  const units: [number, string][] = [[60, 'minute'], [3600, 'hour'], [86400, 'day'], [2592000, 'month'], [31536000, 'year']]
  let label = 'minute'
  let value = Math.floor(seconds / 60)
  for (const [size, name] of units) {
    if (seconds >= size) {
      label = name
      value = Math.floor(seconds / size)
    }
  }
  return `${value} ${label}${value === 1 ? '' : 's'} ago`
}

export function shortSha(sha: string | null | undefined): string {
  return sha ? sha.slice(0, 7) : '—'
}

export function pct(numerator: number, denominator: number): string {
  return denominator > 0 ? `${((100 * numerator) / denominator).toFixed(1)}%` : '—'
}

export function formatNumber(n: number | null | undefined): string {
  return n === null || n === undefined ? '—' : n.toLocaleString()
}

/** Only allow in-app relative paths as post-login redirects (prevents open redirects). */
export function safeNext(next: string | null): string {
  return next && /^\/(?![/\\])/.test(next) ? next : '/app'
}
