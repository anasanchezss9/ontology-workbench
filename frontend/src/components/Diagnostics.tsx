import { ChevronDown, Quote, Search, Wand2 } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { Check, Scan, STATUS_LABEL, scoreTone } from '../api'

const FIX_LABEL: Record<string, string> = {
  comments: 'Descrições com IA', tags_pii: 'Tags de dado pessoal', tags_domain: 'Tags de domínio', pk: 'Chaves primárias',
  fk: 'Chaves estrangeiras', metric_view: 'Metric View com IA', mv_synonyms: 'Sinônimos com IA', certify: 'Certificar',
  deprecate: 'Depreciar', deprecate_raw: 'Depreciar brutas', revoke_broad: 'Revogar acesso amplo', mask: 'Máscara',
  owner_group: 'Dono por grupo',
}
export { FIX_LABEL }

export function CheckCard({ c, open, onToggle, onFix }: { c: Check; open: boolean; onToggle: () => void; onFix: (id: string) => void }) {
  const pct = c.score == null ? '—' : `${Math.round(c.score * 100)}%`
  return (
    <div className={`check st-${c.status} ${open ? 'open' : ''}`} data-check={c.id} data-tour={`check-${c.id}`}>
      <button className="check-head" onClick={onToggle}>
        <span className={`pill st-${c.status}`}>{STATUS_LABEL[c.status]}</span>
        <span className="cid">{c.id}</span>
        <span className="check-txt"><b>{c.title}</b><small>{c.summary}</small></span>
        <span className="check-meter"><i style={{ width: c.score == null ? 0 : `${c.score * 100}%` }} /></span>
        <span className="check-pct">{pct}</span>
        <ChevronDown size={16} className="chev" />
      </button>
      {open && (
        <div className="check-body">
          <div className="practice"><Quote size={14} /> {c.practice}</div>
          {c.impact && (c.status === 'falha' || c.status === 'parcial') && (
            <div className="how impact" data-tour={`impacto-${c.id}`}><b>Impacto no Genie:</b> {c.impact}</div>
          )}
          {c.how && <div className="how"><b>Como resolver:</b> {c.how}</div>}
          {c.fix && c.evidence.length > 0 && (
            <button className="btn btn-lava sm" data-fix={c.id} onClick={() => onFix(c.id)}>
              <Wand2 size={14} /> Gerar correção: {FIX_LABEL[c.fix] ?? c.fix}
            </button>
          )}
          {c.canais && c.canais.length > 0 && (
            <div className="ev canais" data-tour="canais">
              <div className="ev-title">Por canal e cliente <small>respostas reais ligadas ao escopo, sem as perguntas feitas pelo app</small></div>
              <table>
                <thead><tr><th>Canal</th><th>Cliente</th><th>Workspace</th><th>Respostas</th><th>Na camada bruta</th><th>Polegar para baixo</th><th>Erros</th></tr></thead>
                <tbody>
                  {c.canais.map((x, i) => (
                    <tr key={i} className={x.canal.startsWith('MCP') ? 'hl' : ''}>
                      <td><b>{x.canal}</b></td><td>{x.cliente}</td><td className="mono">{x.workspace}</td><td>{x.total}</td>
                      <td className={x.bruta ? 't-falha' : ''}>{x.bruta} <small>({Math.round(100 * x.bruta / Math.max(1, x.total))}%)</small></td>
                      <td>{x.downs}</td><td>{x.erros}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {c.evidence.length > 0 && (
            <div className="ev">
              <table>
                <thead><tr><th>Objeto</th><th>Detalhe</th></tr></thead>
                <tbody>
                  {c.evidence.slice(0, 40).map((e, i) => (
                    <tr key={i}><td className="mono">{e.objeto}</td><td>{e.detalhe}</td></tr>
                  ))}
                </tbody>
              </table>
              {c.evidence_total > 40 && <div className="hint">Mostrando 40 de {c.evidence_total}. Use Exportar JSON para a lista completa.</div>}
            </div>
          )}
        </div>
      )}
    </div>
  )
}

export default function Diagnostics({ scan, layer, setLayer, onFix, focus }: {
  scan: Scan; layer: number | null; setLayer: (l: number | null) => void; onFix: (id: string) => void
  focus?: string | null
}) {
  const [filter, setFilter] = useState<'todos' | 'falha' | 'parcial' | 'ok'>('todos')
  const [q, setQ] = useState('')
  const [open, setOpen] = useState<string | null>(focus ?? null)
  useEffect(() => { if (focus) { setOpen(focus); setFilter('todos'); setQ('') } }, [focus])
  const counts = useMemo(() => {
    const c: Record<string, number> = { todos: scan.checks.length, falha: 0, parcial: 0, ok: 0 }
    scan.checks.forEach((x) => { if (c[x.status] != null) c[x.status]++ })
    return c
  }, [scan])
  const list = scan.checks.filter((c) =>
    (layer == null || c.layer === layer) && (filter === 'todos' || c.status === filter) &&
    (!q || `${c.id} ${c.title} ${c.summary} ${c.evidence.map((e) => e.objeto).join(' ')}`.toLowerCase().includes(q.toLowerCase())))

  return (
    <div className="diag">
      <nav className="layer-nav">
        <button className={layer == null ? 'on' : ''} onClick={() => setLayer(null)}>
          <span>Todas as camadas</span><b>{scan.overall}</b>
        </button>
        {scan.layers.map((l) => {
          const cs = scan.checks.filter((c) => c.layer === l.layer)
          const scored = cs.filter((c) => c.score != null).length
          return (
            <button key={l.layer} className={layer === l.layer ? 'on' : ''} data-layer-nav={l.layer} onClick={() => setLayer(l.layer)}>
              <span>
                <small>Camada {l.layer}</small>{l.name}
                {scored < cs.length && <em className="na-note">{scored} de {cs.length} checks na nota</em>}
              </span>
              <b className={`t-${scoreTone(l.score)}`}>{l.score ?? '—'}</b>
            </button>
          )
        })}
      </nav>
      <div className="diag-main">
        <div className="diag-tools">
          <div className="seg">
            {(['todos', 'falha', 'parcial', 'ok'] as const).map((f) => (
              <button key={f} className={filter === f ? 'on' : ''} onClick={() => setFilter(f)}>
                {f === 'todos' ? 'Todos' : STATUS_LABEL[f]} <span>{counts[f]}</span>
              </button>
            ))}
          </div>
          <label className="search"><Search size={15} /><input placeholder="Buscar tabela, coluna ou check" value={q} onChange={(e) => setQ(e.target.value)} /></label>
        </div>
        {layer != null && <div className="layer-desc">{scan.layers[layer].description}</div>}
        <div className="checks">
          {list.map((c) => (
            <CheckCard key={c.id} c={c} open={open === c.id} onToggle={() => setOpen(open === c.id ? null : c.id)} onFix={onFix} />
          ))}
          {!list.length && <div className="empty">Nenhum check com esse filtro.</div>}
        </div>
      </div>
    </div>
  )
}
