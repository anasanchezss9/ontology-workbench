import { ArrowRight, ChevronDown, GitCompareArrows, TriangleAlert } from 'lucide-react'
import { useState } from 'react'
import { Evidence, Scan, Status } from '../api'

type Kind = 'melhorou' | 'piorou' | 'igual' | 'novo' | 'sem_comparacao'
export interface CheckDiff {
  id: string; title: string; layer: number; kind: Kind
  before: number | null; after: number | null; statusAfter: Status
  resolved: Evidence[]; introduced: Evidence[]; partial: boolean
}

const pct = (s: number | null | undefined) => (s == null ? null : Math.round(s * 100))
const scored = (scan: Scan, layer: number) =>
  scan.checks.filter((c) => c.layer === layer && c.score != null).map((c) => c.id).sort().join(',')

// Diferença por check entre dois scans. A evidência é comparada pelo objeto; se algum lado foi cortado
// (evidence_total maior que a lista), a contagem vale só para a amostra.
export function diffScans(prev: Scan, cur: Scan) {
  const before = new Map(prev.checks.map((c) => [c.id, c]))
  const checks: CheckDiff[] = cur.checks.map((c) => {
    const p = before.get(c.id)
    const after = pct(c.score)
    const base = { id: c.id, title: c.title, layer: c.layer, after, statusAfter: c.status, resolved: [], introduced: [], partial: false }
    if (!p) return { ...base, kind: 'novo', before: null }
    const b = pct(p.score)
    if (b == null || after == null) return { ...base, kind: 'sem_comparacao', before: b }
    const now = new Set(c.evidence.map((e) => e.objeto))
    const old = new Set(p.evidence.map((e) => e.objeto))
    return {
      ...base, before: b, kind: after > b ? 'melhorou' : after < b ? 'piorou' : 'igual',
      resolved: p.evidence.filter((e) => !now.has(e.objeto)), introduced: c.evidence.filter((e) => !old.has(e.objeto)),
      partial: p.evidence_total > p.evidence.length || c.evidence_total > c.evidence.length,
    }
  })
  const scopeA = prev.scope.map((s) => s.schema).sort().join(',')
  const scopeB = cur.scope.map((s) => s.schema).sort().join(',')
  return {
    checks,
    sameScope: scopeA === scopeB,
    // Camadas em que o conjunto de checks que entra na nota mudou: parte da diferença vem disso.
    layersChanged: cur.layers.filter((l) => scored(cur, l.layer) !== scored(prev, l.layer)).map((l) => l.layer),
  }
}

const KIND: Record<Kind, { label: string; cls: string }> = {
  melhorou: { label: 'Melhorou', cls: 'ok' }, piorou: { label: 'Piorou', cls: 'falha' }, igual: { label: 'Igual', cls: 'sem_acesso' },
  novo: { label: 'Check novo', cls: 'parcial' }, sem_comparacao: { label: 'Sem comparação', cls: 'sem_acesso' },
}

function Row({ d }: { d: CheckDiff }) {
  const [open, setOpen] = useState(false)
  const k = KIND[d.kind]
  const has = d.resolved.length + d.introduced.length > 0
  return (
    <div className={`diff-row ${open ? 'open' : ''}`}>
      <button className="diff-head" onClick={() => has && setOpen(!open)} disabled={!has}>
        <span className={`pill st-${k.cls}`}>{k.label}</span>
        <span className="cid">{d.id}</span>
        <span className="diff-title">{d.title}</span>
        <span className="diff-score">
          {d.before ?? '—'} <ArrowRight size={12} /> <b>{d.after ?? '—'}</b>
        </span>
        <span className="diff-ev">
          {d.resolved.length > 0 && <span className="res-ok">{d.resolved.length} resolvido(s)</span>}
          {d.introduced.length > 0 && <span className="res-bad">{d.introduced.length} novo(s)</span>}
          {d.partial && has && <small>na amostra</small>}
        </span>
        {has ? <ChevronDown size={15} className="chev" /> : <span />}
      </button>
      {open && (
        <div className="diff-body">
          {d.resolved.length > 0 && (
            <div><b>Resolvidos</b>{d.resolved.slice(0, 8).map((e, i) => <div key={i} className="mono">{e.objeto}</div>)}
              {d.resolved.length > 8 && <small>e mais {d.resolved.length - 8}</small>}</div>
          )}
          {d.introduced.length > 0 && (
            <div><b>Novos</b>{d.introduced.slice(0, 8).map((e, i) => <div key={i}><span className="mono">{e.objeto}</span> <small>{e.detalhe}</small></div>)}
              {d.introduced.length > 8 && <small>e mais {d.introduced.length - 8}</small>}</div>
          )}
        </div>
      )}
    </div>
  )
}

export default function ScanDiff({ prev, scan }: { prev: Scan; scan: Scan }) {
  const { checks, sameScope, layersChanged } = diffScans(prev, scan)
  const changed = checks.filter((d) => d.kind !== 'igual' || d.resolved.length || d.introduced.length)
    .sort((a, b) => Math.abs((b.after ?? 0) - (b.before ?? 0)) - Math.abs((a.after ?? 0) - (a.before ?? 0)))
  const n = (k: Kind) => checks.filter((d) => d.kind === k).length
  return (
    <div className="card diff-card" id="scan-diff" data-tour="comparacao">
      <div className="card-kicker"><GitCompareArrows size={14} /> O que mudou desde o scan anterior
        <small>{n('melhorou')} melhoraram · {n('piorou')} pioraram{n('novo') ? ` · ${n('novo')} checks novos` : ''}</small>
      </div>
      {!sameScope && (
        <div className="diff-warn"><TriangleAlert size={14} /> O scan anterior leu outros schemas. Compare com cuidado: parte da diferença é de escopo.</div>
      )}
      {layersChanged.length > 0 && (
        <div className="diff-warn"><TriangleAlert size={14} />
          Na{layersChanged.length > 1 ? 's camadas' : ' camada'} {layersChanged.join(', ')}, o conjunto de checks que entra na nota mudou
          (check novo, ou check que ficou ou deixou de ficar sem acesso). Parte da diferença de nota vem disso, não do ambiente.
        </div>
      )}
      {changed.length ? <div className="diff-list">{changed.map((d) => <Row key={d.id} d={d} />)}</div>
        : <div className="empty">Nenhum check mudou de nota nem de evidência.</div>}
    </div>
  )
}
