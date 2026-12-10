export type Status = 'ok' | 'parcial' | 'falha' | 'sem_acesso'

export interface Evidence { objeto: string; detalhe: string }
export interface Check {
  id: string; layer: number; title: string; practice: string; score: number | null; status: Status
  summary: string; evidence: Evidence[]; evidence_total: number; fix: string | null; how: string
  impact?: string
}
export interface Benchmark { space_id: string; title: string; question: string; sql: string }
export interface Layer { layer: number; name: string; description: string; score: number | null; checks: number }
export interface GNode {
  id: string; name: string; schema: string; kind: 'curado' | 'bruto' | 'genie'; type: string; described: boolean
  pk: boolean; certified: boolean; deprecated: boolean; pii: number; consumers: number; columns: number
}
export interface GEdge { from: string; to: string; column: string; declared: boolean; metric?: boolean; genie?: boolean }
export interface Manual { id: string; layer: number; title: string; practice: string }
export interface Scan {
  overall: number; reached_layer: number; layers: Layer[]; checks: Check[]; manual: Manual[]
  scope: { schema: string; kind: 'curado' | 'bruto' }[]
  inventory: Record<string, number>; spaces: { space_id: string; title: string }[]
  errors: Record<string, string>; identity: string; elapsed_s: number
  graph: { nodes: GNode[]; edges: GEdge[] }
  benchmarks?: Benchmark[]
  genie_excluded?: { dashboard: number; lixeira: number }
  _ctx: Record<string, unknown>
  _history?: ScanMeta | { error: string }
}
export interface Config {
  warehouse_configured: boolean; llm_endpoint: string; default_schemas: string[]; default_space: string
  user: string; obo: boolean; history: boolean
}
export type Visibility = 'private' | 'shared'
export interface ScanMeta {
  id: number; created_at: string; owner: string; mine: boolean; visibility: Visibility; identity: string
  schemas: string[]; scope_schemas: string[]; spaces: string[]; space_ids: string[]
  overall: number | null; layers: { layer: number; name: string; score: number | null }[]; elapsed_s: number
}
export interface SavedScan extends ScanMeta { overrides: Record<string, string>; result: Scan }
export interface ScanHistory { enabled: boolean; items: ScanMeta[]; error?: string }
export interface Proposal { object: string; statements: string[]; note: string; risky: boolean }
export interface ValResult {
  question: string; expected_sql: string; genie_sql?: string; genie_text?: string; genie_status?: string
  verdict: 'igual' | 'diferente' | 'sem_sql' | 'erro' | 'sem_gabarito' | 'fonte_errada' | 'sem_fonte_oficial'; detail: string
  target?: 'one' | 'agent'; deep_link?: string
  sources?: { type: 'tabela' | 'agente' | 'page' | 'conhecimento'; name: string; label: string; scope: string; cert?: string }[]
  source_flag?: 'escopo' | 'fora' | 'bruta' | 'desconhecida'
  expected_assets?: string[]; assets?: { asset: string; used: boolean; via: string; label: string }[]
  official?: boolean; value_verdict?: string | null
}
export interface ValSummary {
  results: ValResult[]; accuracy: number | null; target: 'one' | 'agent'
  assets_ok?: number; assets_total?: number; official_ok?: number; value_ok?: number; value_total?: number
  _history?: ValMeta | { error: string }
}
export interface ValMeta {
  id: number; created_at: string; target: 'one' | 'agent'; space_id: string | null; scope_schemas: string[]
  questions: number; accuracy: number | null
  summary: {
    assets_ok?: number; assets_total?: number; official_ok?: number; value_ok?: number; value_total?: number
    verdicts: [string, string][]; question_set: string
  }
}
export interface ValHistory { enabled: boolean; items: ValMeta[]; error?: string }

export async function api<T = any>(path: string, body?: unknown, method?: 'PATCH' | 'DELETE'): Promise<T> {
  const r = await fetch(path, {
    method: method ?? (body === undefined ? 'GET' : 'POST'),
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const t = await r.text()
  let j: any
  try { j = t ? JSON.parse(t) : {} } catch { j = { detail: t } }
  if (!r.ok) throw new Error(typeof j.detail === 'string' ? j.detail : r.statusText)
  return j as T
}

export async function job<T = any>(path: string, body: unknown, onProgress?: (p: string) => void): Promise<T> {
  const { job_id } = await api<{ job_id: string }>(path, body)
  for (;;) {
    await new Promise((r) => setTimeout(r, 1500))
    const j = await api(`/api/jobs/${job_id}`)
    if (onProgress && j.progress) onProgress(j.progress)
    if (j.state === 'done') return j.result as T
    if (j.state === 'error') throw new Error(j.error)
  }
}

export const STATUS_LABEL: Record<string, string> = {
  ok: 'OK', parcial: 'Parcial', falha: 'Falha', sem_acesso: 'Sem acesso',
}

export const scoreTone = (v: number | null | undefined) =>
  v == null ? 'na' : v >= 80 ? 'ok' : v >= 40 ? 'parcial' : 'falha'

export const short = (fq: string) => fq.split('.').slice(-1)[0]
