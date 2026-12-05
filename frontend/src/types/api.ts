export type Role = 'owner' | 'admin' | 'member' | 'viewer'

export interface Org { id: number; name: string; slug: string; is_personal: boolean; role: Role }
export interface User {
  id: number
  email: string
  display_name: string
  avatar_url: string | null
  github_login: string | null
  has_password: boolean
  organizations: Org[]
  github_oauth_enabled: boolean
}
export interface Notification { id: number; created_at: string; kind: string; message: string; link: string | null; read_at: string | null }

export type JobStatus = 'queued' | 'running' | 'succeeded' | 'failed'
export interface SnapshotBrief { id: number; ref: string; commit_sha: string | null; status: JobStatus; error: string | null; created_at: string; finished_at: string | null }
export interface Repository {
  id: number
  organization_id: number
  full_name: string
  description: string | null
  default_branch: string
  is_private: boolean
  primary_language: string | null
  stars: number
  html_url: string | null
  pushed_at: string | null
  created_at: string
  latest_snapshot: SnapshotBrief | null
}
export interface GitHubRepo { full_name: string; description: string | null; private: boolean; language: string | null; stargazers_count: number; pushed_at: string | null; default_branch: string }

export interface Concern { kind: string; severity: string; title: string; detail: string; evidence: string[] }
export interface Summary {
  stats: Record<string, number | boolean>
  languages: { language: string; files: number; lines: number; percent: number }[]
  frameworks: { name: string; evidence: string }[]
  entry_points: { path: string; reason: string }[]
  important_modules: { path: string; fan_in: number; fan_out: number; symbols: number; lines: number; doc: string | null; top_symbols: string[] }[]
  dependency_graph: { depth: number; nodes: { id: string; files: number; role: string | null }[]; edges: { source: string; target: string; weight: number }[] }
  external_dependencies: { name: string; references: number }[]
  concerns: Concern[]
  layers: { directory: string; files: number; role: string }[]
  architecture: string
}
export interface Snapshot extends SnapshotBrief { repository_id: number; summary: Summary }
export interface FileBrief { path: string; language: string | null; line_count: number; size_bytes: number; is_test: boolean; symbol_count: number }
export interface CodeSymbol { id: number; name: string; kind: string; parent: string | null; line_start: number; line_end: number; signature: string | null; doc: string | null; complexity: number }
export interface FileDetail {
  path: string
  language: string | null
  line_count: number
  is_test: boolean
  doc: string | null
  imports: string[]
  internal_deps: string[]
  dependents: string[]
  symbols: CodeSymbol[]
  documentation: string
  content: string | null
  content_unavailable_reason: string | null
}
export interface SearchResult { type: 'symbol' | 'file'; name: string; kind?: string; parent?: string | null; path: string; line: number; signature?: string | null; doc: string | null; score: number; matched_terms: string[] }

export type TaskStatus = 'backlog' | 'todo' | 'in_progress' | 'in_review' | 'done' | 'cancelled'
export type TaskPriority = 'low' | 'medium' | 'high' | 'critical'
export interface Project { id: number; organization_id: number; name: string; description: string | null; repository_id: number | null; created_at: string; task_counts: Record<string, number> }
export interface Criterion { id: number; position: number; text: string; is_met: boolean; evidence: string | null }
export interface TaskEvent { id: number; actor_id: number | null; created_at: string; kind: string; data: Record<string, unknown> }
export interface Task {
  id: number
  project_id: number
  kind: 'task' | 'bug' | 'feature'
  title: string
  description: string | null
  technical_requirements: string | null
  status: TaskStatus
  priority: TaskPriority
  assignee_id: number | null
  repository_id: number | null
  branch: string | null
  pull_request_id: number | null
  expected_paths: string[]
  created_at: string
  updated_at: string
  criteria: Criterion[]
  events?: TaskEvent[]
}
export interface Member { user_id: number; email: string; display_name: string; role: Role }

export type Severity = 'info' | 'low' | 'medium' | 'high' | 'critical'
export type FindingStatus = 'open' | 'accepted' | 'rejected' | 'dismissed'
export interface GitHubPull { number: number; title: string; state: string; user: string | null; head_ref: string; base_ref: string; updated_at: string | null; imported_id: number | null }
export interface Pull {
  id: number
  repository_id: number
  number: number
  title: string
  body: string | null
  author_login: string | null
  state: string
  base_ref: string
  head_ref: string
  base_sha: string
  head_sha: string
  html_url: string | null
  additions: number
  deletions: number
  created_at: string
  latest_review: { id: number; status: string; verdict: string | null; open_findings: number; total_findings: number } | null
}
export interface DiffLine { kind: 'add' | 'del' | 'ctx'; old_line: number | null; new_line: number | null; text: string }
export interface PullFile { path: string; previous_path: string | null; status: string; additions: number; deletions: number; lines: DiffLine[]; patch_available: boolean }
export interface PullDetail extends Pull { files: PullFile[]; reviews: { id: number; status: string; head_sha: string; created_at: string; verdict: string | null; findings: number }[] }
export interface Finding {
  id: number
  source: 'static' | 'semgrep' | 'ai'
  rule_id: string
  title: string
  category: string
  severity: Severity
  file_path: string
  line_start: number
  line_end: number
  explanation: string
  impact: string
  reproduction: string | null
  suggestion: string
  evidence: string
  confidence: number | null
  status: FindingStatus
  decided_by_id: number | null
  decided_at: string | null
  decision_note: string | null
  verification: string
}
export interface ReviewComment { id: number; author_id: number | null; created_at: string; file_path: string | null; line: number | null; finding_id: number | null; body: string }
export interface Review {
  id: number
  pull_request_id: number
  head_sha: string
  status: string
  error: string | null
  analyzers: string[]
  verdict: 'approve' | 'request_changes' | 'comment' | null
  verdict_by_id: number | null
  verdict_at: string | null
  verdict_note: string | null
  created_at: string
  findings: Finding[]
  comments: ReviewComment[]
  is_stale: boolean
}

export interface TestRun {
  id: number
  repository_id: number
  source: 'sandbox' | 'upload'
  status: 'queued' | 'running' | 'completed' | 'error'
  ref: string
  commit_sha: string | null
  pull_request_id: number | null
  framework: string | null
  total: number
  passed: number
  failed: number
  errors: number
  skipped: number
  duration_seconds: number | null
  coverage_percent: number | null
  error_message: string | null
  created_at: string
  finished_at: string | null
}
export interface TestCase { id: number; test_id: string; name: string; classname: string | null; file: string | null; status: string; duration_seconds: number | null; message: string | null; details: string | null }
export interface TestRunDetail extends TestRun { log: string | null; environment: Record<string, unknown>; command: string | null; cases: TestCase[] }
export interface Regression {
  id: number
  repository_id: number
  base_run_id: number
  head_run_id: number
  pull_request_id: number | null
  created_at: string
  newly_failing: { test_id: string; status: string; message: string | null; base_status: string | null; note?: string }[]
  still_failing: { test_id: string; status: string; message: string | null }[]
  fixed: { test_id: string }[]
  added_tests: string[]
  removed_tests: string[]
  related_changes: Record<string, { path: string; reasons: string[] }[]>
  verdict: 'regressions_found' | 'no_regressions_detected' | 'inconclusive'
  notes: string[]
}
export interface Investigation {
  id: number
  repository_id: number
  test_run_id: number | null
  regression_report_id: number | null
  title: string
  status: 'open' | 'root_cause_confirmed' | 'closed'
  failure_groups: { signature: string; exception_type: string; sample_message: string; tests: string[]; frames: { path: string; line: number; function: string }[] }[]
  suspected_causes: { path: string; score: number; strength: string; modified_in_change: boolean; evidence: string[]; status: string }[]
  debugging_steps: string[]
  confirmed_cause: string | null
  confirmation_evidence: string | null
  confirmed_by_id: number | null
  confirmed_at: string | null
  notes: { author_id: number | null; at: string; text: string; system?: boolean }[]
  created_at: string
}
export interface Metric {
  key: string
  label: string
  definition: string
  unit: string
  value: number | null
  sample_size: number
  series: { t: string; v?: number; [k: string]: unknown }[]
  status: 'ok' | 'insufficient_data'
  reason: string | null
}
export interface Analytics { range: { since: string; until: string }; repository_ids: number[]; metrics: Metric[]; breakdowns: { findings_by_category: Record<string, number>; investigations: number } }
export interface Dashboard {
  counts: Record<string, number>
  my_tasks: { id: number; title: string; status: TaskStatus; priority: TaskPriority; project_id: number }[]
  recent_runs: { id: number; repository_id: number; ref: string; status: string; passed: number; failed: number; total: number; created_at: string }[]
  pending_reviews: { id: number; pull_request_id: number; title: string; number: number; findings: number }[]
}
