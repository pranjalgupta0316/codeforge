import { useQuery } from '@tanstack/react-query'
import type { FormEvent } from 'react'
import { useEffect, useMemo, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { Badge, Button, Card, cx, EmptyState, ErrorState, Input, Loading, Mono, PageHeader, Tabs } from '../components/ui'
import { api } from '../services/api'
import type { FileBrief, FileDetail, Repository, SearchResult } from '../types/api'

interface TreeNode { name: string; path: string; children: Map<string, TreeNode>; file?: FileBrief }

function buildTree(files: FileBrief[]): TreeNode {
  const root: TreeNode = { name: '', path: '', children: new Map() }
  for (const f of files) {
    let node = root
    const parts = f.path.split('/')
    parts.forEach((part, i) => {
      const path = parts.slice(0, i + 1).join('/')
      if (!node.children.has(part)) node.children.set(part, { name: part, path, children: new Map() })
      node = node.children.get(part)!
      if (i === parts.length - 1) node.file = f
    })
  }
  return root
}

function TreeView({ node, selected, onSelect, depth = 0, expanded, toggle }: { node: TreeNode; selected: string | null; onSelect: (p: string) => void; depth?: number; expanded: Set<string>; toggle: (p: string) => void }) {
  const entries = [...node.children.values()].sort((a, b) => (a.file ? 1 : 0) - (b.file ? 1 : 0) || a.name.localeCompare(b.name))
  return (
    <ul role={depth === 0 ? 'tree' : 'group'}>
      {entries.map((child) => (
        <li key={child.path} role="treeitem" aria-expanded={child.file ? undefined : expanded.has(child.path)} aria-selected={selected === child.path}>
          <button
            className={cx('flex w-full items-center gap-1 truncate rounded px-1 py-0.5 text-left text-[13px] hover:bg-slate-100 dark:hover:bg-slate-800', selected === child.path && 'bg-brand-50 text-brand-700 dark:bg-brand-950 dark:text-brand-300')}
            style={{ paddingLeft: depth * 12 + 4 }}
            onClick={() => (child.file ? onSelect(child.path) : toggle(child.path))}
            title={child.path}
          >
            <span className="w-3 text-slate-400">{child.file ? '' : expanded.has(child.path) ? '▾' : '▸'}</span>
            <span className="truncate">{child.name}</span>
            {child.file?.is_test && <span className="ml-auto text-[10px] text-emerald-600">test</span>}
          </button>
          {!child.file && expanded.has(child.path) && <TreeView node={child} selected={selected} onSelect={onSelect} depth={depth + 1} expanded={expanded} toggle={toggle} />}
        </li>
      ))}
    </ul>
  )
}

function CodeView({ detail, highlight }: { detail: FileDetail; highlight: number | null }) {
  useEffect(() => {
    if (highlight) document.getElementById(`L${highlight}`)?.scrollIntoView({ block: 'center' })
  }, [highlight, detail.path])
  if (detail.content === null) return <EmptyState title="Source not available" description={detail.content_unavailable_reason ?? undefined} />
  const symbolStarts = new Map(detail.symbols.map((s) => [s.line_start, s]))
  return (
    <div className="max-h-[70vh] overflow-auto rounded-md border border-slate-200 bg-slate-50 font-mono text-[12.5px] leading-5 dark:border-slate-800 dark:bg-slate-950">
      <table className="w-full border-collapse">
        <tbody>
          {detail.content.split('\n').map((line, i) => {
            const n = i + 1
            const sym = symbolStarts.get(n)
            return (
              <tr key={n} id={`L${n}`} className={cx(highlight === n && 'bg-amber-100 dark:bg-amber-900/30')}>
                <td className="w-12 select-none border-r border-slate-200 pr-2 text-right align-top text-slate-400 dark:border-slate-800">{n}</td>
                <td className="pl-3 whitespace-pre" title={sym ? `${sym.kind} ${sym.name} · complexity ${sym.complexity}` : undefined}>{line || ' '}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

function Markdown({ text }: { text: string }) {
  // Minimal, safe rendering of our own generated markdown (no HTML injection: everything is text nodes).
  return (
    <div className="prose-md space-y-1">
      {text.split('\n').map((line, i) => {
        const inline = (s: string) => s.split('`').map((part, j) => (j % 2 ? <Mono key={j}>{part}</Mono> : part.replace(/\*\*/g, '')))
        if (line.startsWith('# ')) return <h1 key={i}>{inline(line.slice(2))}</h1>
        if (line.startsWith('## ')) return <h2 key={i}>{line.slice(3)}</h2>
        if (/^\s*- /.test(line)) return <li key={i} style={{ marginLeft: line.search(/\S/) * 8 + 16 }}>{inline(line.replace(/^\s*- /, ''))}</li>
        return line ? <p key={i}>{inline(line.replace(/^_|_$/g, ''))}</p> : null
      })}
    </div>
  )
}

export default function RepositoryExplorer() {
  const { repoId } = useParams()
  const [params, setParams] = useSearchParams()
  const selected = params.get('path')
  const line = params.get('line') ? Number(params.get('line')) : null
  const [filter, setFilter] = useState('')
  const [query, setQuery] = useState('')
  const [submitted, setSubmitted] = useState('')
  const [definition, setDefinition] = useState('')
  const [tab, setTab] = useState<'code' | 'symbols' | 'deps' | 'docs'>('code')
  const [expanded, setExpanded] = useState<Set<string>>(new Set())

  const repo = useQuery({ queryKey: ['repository', repoId], queryFn: () => api.get<Repository>(`/api/repositories/${repoId}`) })
  const snapId = repo.data?.latest_snapshot?.status === 'succeeded' ? repo.data.latest_snapshot.id : null
  const files = useQuery({ queryKey: ['files', snapId], queryFn: () => api.get<FileBrief[]>(`/api/snapshots/${snapId}/files`), enabled: !!snapId })
  const detail = useQuery({ queryKey: ['file', snapId, selected], queryFn: () => api.get<FileDetail>(`/api/snapshots/${snapId}/file`, { path: selected! }), enabled: !!snapId && !!selected })
  const search = useQuery({ queryKey: ['search', snapId, submitted], queryFn: () => api.get<{ results: SearchResult[]; method: string }>(`/api/snapshots/${snapId}/search`, { q: submitted }), enabled: !!snapId && !!submitted })
  const defs = useQuery({ queryKey: ['defs', snapId, definition], queryFn: () => api.get<{ path: string; line: number; kind: string; signature: string | null }[]>(`/api/snapshots/${snapId}/definitions`, { name: definition }), enabled: !!snapId && !!definition })

  const visible = useMemo(() => (files.data ?? []).filter((f) => !filter || f.path.toLowerCase().includes(filter.toLowerCase())), [files.data, filter])
  const tree = useMemo(() => buildTree(visible), [visible])
  const open = (path: string, ln?: number) => {
    const parts = path.split('/')
    setExpanded((prev) => new Set([...prev, ...parts.slice(0, -1).map((_, i) => parts.slice(0, i + 1).join('/'))]))
    setParams(ln ? { path, line: String(ln) } : { path })
    setTab('code')
  }
  useEffect(() => {
    if (selected) {
      const parts = selected.split('/')
      setExpanded((prev) => new Set([...prev, ...parts.slice(0, -1).map((_, i) => parts.slice(0, i + 1).join('/'))]))
    }
  }, [selected])
  const toggle = (p: string) => setExpanded((prev) => { const next = new Set(prev); if (next.has(p)) next.delete(p); else next.add(p); return next })

  if (repo.isLoading) return <Loading />
  if (repo.error || !repo.data) return <ErrorState error={repo.error} />
  if (!snapId) return <EmptyState title="No completed analysis" description="Analyze the repository before exploring it." action={<Link className="text-brand-600 underline" to={`/app/repositories/${repoId}`}>Go to overview</Link>} />

  return (
    <>
      <PageHeader crumbs={[{ label: 'Repositories', to: '/app/repositories' }, { label: repo.data.full_name, to: `/app/repositories/${repoId}` }, { label: 'Explorer' }]} title="Repository explorer" />
      <form className="mb-4 flex flex-wrap gap-2" onSubmit={(e: FormEvent) => { e.preventDefault(); setSubmitted(query.trim()) }}>
        <Input aria-label="Search the code" placeholder='Search code in plain words, e.g. "where are users authenticated"' value={query} onChange={(e) => setQuery(e.target.value)} className="min-w-64 flex-1" />
        <Button type="submit">Search</Button>
      </form>
      {submitted && (
        <Card className="mb-4" title={`Results for “${submitted}”`} actions={<button className="text-xs text-slate-500 hover:underline" onClick={() => setSubmitted('')}>Clear</button>}>
          {search.isLoading ? <Loading /> : search.error ? <ErrorState error={search.error} /> : !search.data?.results.length ? <p className="text-sm text-slate-500">No matches. Try different words or identifiers.</p> : (
            <>
              <p className="mb-2 text-xs text-slate-500">Method: {search.data.method}</p>
              <ul className="max-h-72 space-y-1 overflow-y-auto">
                {search.data.results.map((r, i) => (
                  <li key={i}>
                    <button className="w-full rounded px-2 py-1 text-left text-sm hover:bg-slate-100 dark:hover:bg-slate-800" onClick={() => open(r.path, r.line)}>
                      <Badge tone={r.type === 'file' ? 'gray' : 'violet'}>{r.kind ?? r.type}</Badge> <span className="font-medium">{r.parent ? `${r.parent}.` : ''}{r.name}</span>
                      <span className="ml-2 font-mono text-xs text-slate-500">{r.path}:{r.line}</span>
                      <span className="ml-2 text-xs text-slate-400">matched: {r.matched_terms.join(', ')}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </>
          )}
        </Card>
      )}
      <div className="grid gap-4 lg:grid-cols-[280px_1fr]">
        <Card className="lg:max-h-[78vh] lg:overflow-y-auto">
          <Input aria-label="Filter files" placeholder="Filter files…" value={filter} onChange={(e) => setFilter(e.target.value)} className="mb-2" />
          {files.isLoading ? <Loading /> : <TreeView node={tree} selected={selected} onSelect={(p) => open(p)} expanded={filter ? new Set(visible.flatMap((f) => f.path.split('/').slice(0, -1).map((_, i, a) => a.slice(0, i + 1).join('/')))) : expanded} toggle={toggle} />}
          <p className="mt-2 text-xs text-slate-500">{visible.length} files</p>
        </Card>
        <div className="min-w-0">
          {!selected ? (
            <Card>
              <EmptyState title="Select a file" description="Pick a file from the tree, search in plain words, or jump to a definition." />
              <form className="mt-4 flex gap-2" onSubmit={(e) => { e.preventDefault(); setDefinition((e.currentTarget.elements.namedItem('def') as HTMLInputElement).value.trim()) }}>
                <Input name="def" aria-label="Symbol name" placeholder="Go to definition: exact symbol name" />
                <Button type="submit" variant="secondary">Find</Button>
              </form>
              {defs.data && (defs.data.length ? <ul className="mt-2 text-sm">{defs.data.map((d) => <li key={`${d.path}:${d.line}`}><button className="hover:underline" onClick={() => open(d.path, d.line)}><Mono>{d.path}:{d.line}</Mono> {d.signature}</button></li>)}</ul> : <p className="mt-2 text-sm text-slate-500">No definition named “{definition}”.</p>)}
            </Card>
          ) : detail.isLoading ? <Loading /> : detail.error || !detail.data ? <ErrorState error={detail.error} /> : (
            <Card title={<span className="font-mono text-sm">{detail.data.path}</span>} actions={<span className="text-xs text-slate-500">{detail.data.language ?? 'unknown'} · {detail.data.line_count} lines</span>}>
              <Tabs value={tab} onChange={setTab} tabs={[{ id: 'code', label: 'Code' }, { id: 'symbols', label: `Symbols (${detail.data.symbols.length})` }, { id: 'deps', label: `Dependencies (${detail.data.internal_deps.length}/${detail.data.dependents.length})` }, { id: 'docs', label: 'Documentation' }]} />
              {tab === 'code' && <CodeView detail={detail.data} highlight={line} />}
              {tab === 'symbols' && (
                detail.data.symbols.length === 0 ? <p className="text-sm text-slate-500">No functions or classes were extracted from this file.</p> : (
                  <table className="w-full text-sm">
                    <thead className="text-left text-xs text-slate-500"><tr><th className="py-1">Symbol</th><th>Kind</th><th>Lines</th><th>Complexity</th></tr></thead>
                    <tbody>
                      {detail.data.symbols.map((s) => (
                        <tr key={s.id} className="border-t border-slate-100 dark:border-slate-800">
                          <td className="py-1"><button className="text-left hover:underline" onClick={() => open(detail.data.path, s.line_start)}><Mono>{s.signature ?? s.name}</Mono></button>{s.doc && <p className="text-xs text-slate-500">{s.doc.split('\n')[0]}</p>}</td>
                          <td>{s.parent ? `method of ${s.parent}` : s.kind}</td>
                          <td className="tabular-nums">{s.line_start}–{s.line_end}</td>
                          <td>{s.kind === 'class' ? '—' : <Badge tone={s.complexity > 15 ? 'red' : s.complexity > 8 ? 'amber' : 'gray'}>{s.complexity}</Badge>}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )
              )}
              {tab === 'deps' && (
                <div className="grid gap-4 md:grid-cols-2">
                  <div><p className="mb-1 text-sm font-medium">Imports (inside repository)</p><ul className="space-y-0.5">{detail.data.internal_deps.map((d) => <li key={d}><button className="hover:underline" onClick={() => open(d)}><Mono>{d}</Mono></button></li>)}{!detail.data.internal_deps.length && <li className="text-sm text-slate-500">None</li>}</ul>
                    <p className="mt-3 mb-1 text-sm font-medium">All import specifiers</p><p className="font-mono text-xs break-words text-slate-500">{detail.data.imports.join(', ') || 'None'}</p></div>
                  <div><p className="mb-1 text-sm font-medium">Imported by</p><ul className="space-y-0.5">{detail.data.dependents.map((d) => <li key={d}><button className="hover:underline" onClick={() => open(d)}><Mono>{d}</Mono></button></li>)}{!detail.data.dependents.length && <li className="text-sm text-slate-500">No modules import this file.</li>}</ul></div>
                </div>
              )}
              {tab === 'docs' && <Markdown text={detail.data.documentation} />}
            </Card>
          )}
        </div>
      </div>
    </>
  )
}
