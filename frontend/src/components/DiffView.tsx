import { Fragment, useState } from 'react'
import type { DiffLine, Finding, PullFile, ReviewComment } from '../types/api'
import { Button, cx, SeverityBadge, Textarea } from './ui'

export interface SideBySideRow { left: DiffLine | null; right: DiffLine | null }

/** Pair deletions with additions so modified lines sit next to each other. */
export function toSideBySide(lines: DiffLine[]): SideBySideRow[] {
  const rows: SideBySideRow[] = []
  let dels: DiffLine[] = []
  let adds: DiffLine[] = []
  const flush = () => {
    for (let i = 0; i < Math.max(dels.length, adds.length); i++) rows.push({ left: dels[i] ?? null, right: adds[i] ?? null })
    dels = []
    adds = []
  }
  for (const line of lines) {
    if (line.kind === 'del') dels.push(line)
    else if (line.kind === 'add') adds.push(line)
    else {
      flush()
      rows.push({ left: line, right: line })
    }
  }
  flush()
  return rows
}

/** True when row i is not contiguous with the row before it (a new diff hunk starts). */
export function startsNewHunk(rows: SideBySideRow[], i: number): boolean {
  if (i === 0) return false
  const prev = rows[i - 1]
  const cur = rows[i]
  const prevNew = prev.right?.new_line ?? null
  const curNew = cur.right?.new_line ?? null
  if (prevNew !== null && curNew !== null) return curNew - prevNew > 1
  const prevOld = prev.left?.old_line ?? null
  const curOld = cur.left?.old_line ?? null
  return prevOld !== null && curOld !== null && curOld - prevOld > 1
}

function Cell({ line, side }: { line: DiffLine | null; side: 'left' | 'right' }) {
  const n = line ? (side === 'left' ? line.old_line : line.new_line) : null
  const bg = !line ? 'bg-slate-100/70 dark:bg-slate-900' : line.kind === 'del' ? 'bg-red-50 dark:bg-red-950/40' : line.kind === 'add' ? 'bg-emerald-50 dark:bg-emerald-950/40' : ''
  return (
    <>
      <td className={cx('w-10 select-none border-r border-slate-200 pr-1.5 text-right align-top text-slate-400 dark:border-slate-800', bg)}>{n ?? ''}</td>
      <td className={cx('w-1/2 pl-2 align-top whitespace-pre-wrap break-all', bg)}>
        {line && <span className="mr-1 select-none text-slate-400">{line.kind === 'add' ? '+' : line.kind === 'del' ? '−' : ' '}</span>}
        {line?.text}
      </td>
    </>
  )
}

export function FileDiff({ file, findings, comments, onComment, onSelectFinding }: {
  file: PullFile
  findings: Finding[]
  comments: ReviewComment[]
  onComment: (path: string, line: number, body: string) => Promise<unknown>
  onSelectFinding: (id: number) => void
}) {
  const [collapsed, setCollapsed] = useState(false)
  const [commentAt, setCommentAt] = useState<number | null>(null)
  const [body, setBody] = useState('')
  const rows = toSideBySide(file.lines)
  // Findings are anchored at their first line; ones outside the visible hunks are listed at the top of the file.
  const findingsAt = (line: number | null) => (line === null ? [] : findings.filter((f) => f.line_start === line))
  const shownFindingLines = new Set(rows.map((r) => r.right?.new_line).filter((n): n is number => n !== null && n !== undefined))
  const fileLevel = findings.filter((f) => !shownFindingLines.has(f.line_start))

  return (
    <section className="overflow-hidden rounded-lg border border-slate-200 dark:border-slate-800" aria-label={`Diff of ${file.path}`}>
      <header className="flex items-center gap-2 border-b border-slate-200 bg-slate-50 px-3 py-2 text-sm dark:border-slate-800 dark:bg-slate-900">
        <button aria-expanded={!collapsed} aria-label={collapsed ? 'Expand file' : 'Collapse file'} onClick={() => setCollapsed((c) => !c)} className="text-slate-500">{collapsed ? '▸' : '▾'}</button>
        <span className="font-mono">{file.previous_path && file.previous_path !== file.path ? `${file.previous_path} → ` : ''}{file.path}</span>
        <span className="text-xs text-slate-500">{file.status}</span>
        <span className="ml-auto text-xs"><span className="text-emerald-600">+{file.additions}</span> <span className="text-red-600">−{file.deletions}</span></span>
        {findings.length > 0 && <span className="text-xs text-amber-600">{findings.length} finding{findings.length > 1 ? 's' : ''}</span>}
      </header>
      {!collapsed && (
        <>
          {fileLevel.length > 0 && (
            <ul className="border-b border-slate-200 bg-amber-50/50 px-3 py-2 text-sm dark:border-slate-800 dark:bg-amber-950/20">
              {fileLevel.map((f) => <li key={f.id}><button className="text-left hover:underline" onClick={() => onSelectFinding(f.id)}><SeverityBadge severity={f.severity} /> {f.title}</button></li>)}
            </ul>
          )}
          {!file.patch_available ? <p className="p-3 text-sm text-slate-500">GitHub did not provide a text diff for this file (binary or too large).</p> : (
            <div className="overflow-x-auto">
              <table className="w-full table-fixed border-collapse font-mono text-[12px] leading-5">
                <tbody>
                  {rows.map((row, i) => {
                    const ln = row.right?.new_line ?? null
                    const here = findingsAt(ln)
                    const lineComments = comments.filter((c) => c.file_path === file.path && c.line === ln && ln !== null)
                    return (
                      <Fragment key={i}>
                        {startsNewHunk(rows, i) && (
                          <tr aria-hidden="true"><td colSpan={5} className="border-y border-slate-200 bg-slate-50 px-3 text-center text-slate-400 dark:border-slate-800 dark:bg-slate-900">⋯</td></tr>
                        )}
                        <tr className="group">
                          <Cell line={row.left} side="left" />
                          <Cell line={row.right} side="right" />
                          <td className="w-6 align-top">
                            {ln !== null && <button aria-label={`Comment on line ${ln}`} className="invisible text-brand-600 group-hover:visible focus:visible" onClick={() => { setCommentAt(ln); setBody('') }}>+</button>}
                          </td>
                        </tr>
                        {here.map((f) => (
                          <tr key={`f${f.id}`}><td colSpan={5} className="border-y border-amber-200 bg-amber-50 px-3 py-1.5 font-sans text-sm dark:border-amber-900 dark:bg-amber-950/30">
                            <button className="text-left hover:underline" onClick={() => onSelectFinding(f.id)}><SeverityBadge severity={f.severity} /> <span className="font-medium">{f.title}</span> <span className="text-xs text-slate-500">{f.rule_id} · {f.status}</span></button>
                          </td></tr>
                        ))}
                        {lineComments.map((c) => (
                          <tr key={`c${c.id}`}><td colSpan={5} className="border-y border-sky-200 bg-sky-50 px-3 py-1.5 font-sans text-sm whitespace-pre-wrap dark:border-sky-900 dark:bg-sky-950/30">💬 {c.body}</td></tr>
                        ))}
                        {commentAt === ln && ln !== null && (
                          <tr><td colSpan={5} className="bg-slate-50 p-2 font-sans dark:bg-slate-900">
                            <form onSubmit={async (e) => { e.preventDefault(); if (!body.trim()) return; await onComment(file.path, ln, body); setCommentAt(null) }}>
                              <Textarea aria-label={`Comment on line ${ln}`} rows={2} autoFocus value={body} onChange={(e) => setBody(e.target.value)} placeholder={`Comment on line ${ln}`} />
                              <div className="mt-1 flex gap-2"><Button type="submit">Comment</Button><Button type="button" variant="secondary" onClick={() => setCommentAt(null)}>Cancel</Button></div>
                            </form>
                          </td></tr>
                        )}
                      </Fragment>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </section>
  )
}
