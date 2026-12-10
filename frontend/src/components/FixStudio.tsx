import { AlertTriangle, CheckCircle2, Loader2, Play, ShieldAlert, Sparkles, Wand2, XCircle } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Proposal, Scan, api, job } from '../api'
import { FIX_LABEL } from './Diagnostics'

const AI_FIX = new Set(['comments', 'metric_view', 'mv_synonyms'])

interface Row extends Proposal { selected: boolean; sql: string[]; result?: { ok: boolean; message: string }[]; running?: boolean }

export default function FixStudio({ scan, checkId, setCheckId, toast, onApplied }: {
  scan: Scan; checkId: string | null; setCheckId: (id: string) => void
  toast: (msg: string, tone?: 'ok' | 'bad') => void; onApplied: () => void
}) {
  const fixable = scan.checks.filter((c) => c.fix && c.evidence.length)
  const cur = fixable.find((c) => c.id === checkId) ?? null
  const [rows, setRows] = useState<Row[] | null>(null)
  const [loading, setLoading] = useState(false)
  const [err, setErr] = useState('')
  const [confirm, setConfirm] = useState(false)
  const [applying, setApplying] = useState(false)

  useEffect(() => { setRows(null); setErr('') }, [checkId])

  async function generate() {
    if (!cur) return
    setLoading(true); setErr(''); setRows(null)
    try {
      const res = await job<{ proposals: Proposal[] }>('/api/fix/propose', { kind: cur.fix, evidence: cur.evidence, meta: scan._ctx })
      setRows(res.proposals.map((p) => ({ ...p, sql: p.statements, selected: p.statements.length > 0 && !p.risky })))
    } catch (e: any) { setErr(e.message) } finally { setLoading(false) }
  }

  async function applyAll() {
    if (!rows) return
    setConfirm(false); setApplying(true)
    let ok = 0, bad = 0
    for (let i = 0; i < rows.length; i++) {
      const r = rows[i]
      if (!r.selected || !r.sql.length) continue
      setRows((rs) => rs!.map((x, j) => (j === i ? { ...x, running: true } : x)))
      try {
        const res = await api<{ results: { ok: boolean; message: string }[] }>('/api/fix/apply', { statements: r.sql })
        res.results.forEach((x) => (x.ok ? ok++ : bad++))
        setRows((rs) => rs!.map((x, j) => (j === i ? { ...x, running: false, result: res.results, selected: !res.results.every((y) => y.ok) } : x)))
      } catch (e: any) {
        bad++
        setRows((rs) => rs!.map((x, j) => (j === i ? { ...x, running: false, result: [{ ok: false, message: e.message }] } : x)))
      }
    }
    setApplying(false)
    toast(bad ? `${ok} comando(s) aplicados, ${bad} com erro` : `${ok} comando(s) aplicados com a sua identidade`, bad ? 'bad' : 'ok')
    if (ok) onApplied()
  }

  const nSel = rows?.filter((r) => r.selected && r.sql.length).reduce((a, r) => a + r.sql.length, 0) ?? 0

  return (
    <div className="fix">
      <div className="fix-list">
        <div className="fix-list-title">O que o app sabe corrigir</div>
        {fixable.map((c) => (
          <button key={c.id} className={`fix-item ${checkId === c.id ? 'on' : ''}`} data-fix-item={c.id} onClick={() => setCheckId(c.id)}>
            <span className={`dot st-${c.status}`} />
            <span className="fi-txt"><b>{FIX_LABEL[c.fix!] ?? c.fix}</b><small>{c.id} · {c.title}</small></span>
            <span className="fi-n">{c.evidence_total}</span>
            {AI_FIX.has(c.fix!) && <span className="ai-tag"><Sparkles size={11} />IA</span>}
          </button>
        ))}
      </div>
      <div className="fix-main">
        <div className="safe-note"><ShieldAlert size={16} />
          Cada correção vira SQL para você revisar e editar. Ao aplicar, roda com <b>a sua identidade</b>; só COMMENT, SET TAGS,
          PK/FK, máscara, Metric View, REVOKE e OWNER são aceitos.
        </div>
        {!cur && <div className="empty big"><Wand2 size={28} />Escolha uma correção à esquerda.</div>}
        {cur && (
          <>
            <div className="fix-top" data-tour="fix-topo">
              <div>
                <div className="fix-kicker">{cur.id} · camada {cur.layer}</div>
                <h3>{FIX_LABEL[cur.fix!]}</h3>
                <p>{cur.how}</p>
              </div>
              <button className="btn btn-lava" id="fix-gen" onClick={generate} disabled={loading}>
                {loading ? <Loader2 size={16} className="spin" /> : AI_FIX.has(cur.fix!) ? <Sparkles size={16} /> : <Wand2 size={16} />}
                {loading ? 'Gerando…' : 'Gerar propostas'}
              </button>
            </div>
            {err && <div className="err">{err}</div>}
            {loading && <div className="shimmer-list">{[0, 1, 2].map((i) => <div key={i} className="shimmer" />)}</div>}
            {rows && (
              <>
                <div className="fix-bar" data-tour="fix-propostas">
                  <span>{rows.length} proposta(s) · {nSel} comando(s) selecionado(s)</span>
                  <button className="btn btn-navy" id="fix-apply" disabled={!nSel || applying} onClick={() => setConfirm(true)}>
                    {applying ? <Loader2 size={16} className="spin" /> : <Play size={16} />} Aplicar selecionadas
                  </button>
                </div>
                <div className="props" id="fix-out">
                  {rows.map((r, i) => (
                    <div key={i} className={`prop ${r.result ? (r.result.every((x) => x.ok) ? 'done' : 'fail') : ''}`}>
                      <div className="prop-head">
                        <input type="checkbox" checked={r.selected} disabled={!r.sql.length}
                          onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, selected: e.target.checked } : x)))} />
                        <span className="mono obj">{r.object}</span>
                        {r.risky && <span className="pill st-falha"><AlertTriangle size={11} /> muda acesso</span>}
                        {!r.sql.length && <span className="pill st-sem_acesso">sem SQL</span>}
                      </div>
                      <div className="prop-note">{r.note}</div>
                      {r.sql.map((s, k) => (
                        <textarea key={k} className="code" spellCheck={false} value={s}
                          rows={Math.min(16, s.split('\n').reduce((n, ln) => n + Math.max(1, Math.ceil(ln.length / 105)), 0))}
                          onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, sql: x.sql.map((y, n) => (n === k ? e.target.value : y)) } : x)))} />
                      ))}
                      <div className="prop-res">
                        {r.running && <span className="muted"><Loader2 size={14} className="spin" /> aplicando…</span>}
                        {r.result?.map((x, k) => (
                          <span key={k} className={x.ok ? 'res-ok' : 'res-bad'}>
                            {x.ok ? <CheckCircle2 size={14} /> : <XCircle size={14} />} {x.message}
                          </span>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              </>
            )}
          </>
        )}
      </div>
      {confirm && (
        <div className="modal-bg" onClick={() => setConfirm(false)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <h3>Aplicar {nSel} comando(s)?</h3>
            <p>Os comandos rodam no Unity Catalog com a sua identidade, um por vez. Você pode reverter pelo SQL Editor.</p>
            <div className="modal-actions">
              <button className="btn btn-ghost" onClick={() => setConfirm(false)}>Cancelar</button>
              <button className="btn btn-lava" id="confirm-apply" onClick={applyAll}><Play size={16} /> Aplicar</button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
