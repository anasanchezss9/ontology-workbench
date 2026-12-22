import { CheckCircle2, Circle, Loader2, XCircle } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Consumo, Manual, Scan, Terms, ValSummary, job } from '../api'
import { EvolucaoCard, Matriz, useRelatorio } from './Relatorio'
import { GenieMark, OntologyMark } from './Marks'

// ------------------------------------------------------------ plano com IA

function esc(s: string) {
  return s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]!))
}

export function mdToHtml(md: string) {
  const lines = esc(md).split('\n')
  let out = '', list: string | null = null
  const inline = (s: string) => s.replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/`([^`]+)`/g, '<code>$1</code>')
  const close = () => { if (list) { out += `</${list}>`; list = null } }
  for (const ln of lines) {
    let m: RegExpMatchArray | null
    if ((m = ln.match(/^(#{1,4})\s+(.*)/))) { const n = Math.max(2, m[1].length); close(); out += `<h${n}>${inline(m[2])}</h${n}>` }
    else if ((m = ln.match(/^\s*\d+[.)]\s+(.*)/))) { if (list !== 'ol') { close(); out += '<ol>'; list = 'ol' } out += `<li>${inline(m[1])}</li>` }
    else if ((m = ln.match(/^\s*[-*]\s+(.*)/))) {
      if (list === 'ol') out += `<div class="sub">• ${inline(m[1])}</div>`
      else { if (list !== 'ul') { close(); out += '<ul>'; list = 'ul' } out += `<li>${inline(m[1])}</li>` }
    } else if (ln.trim() === '') { if (list !== 'ol') close() }
    else { close(); out += `<p>${inline(ln)}</p>` }
  }
  close()
  return out
}

export function AiPlan({ scan, manual, prev = null, consumo = null, termos = null, validacao = null, goRel }: {
  scan: Scan; manual: Record<string, string>; prev?: Scan | null; consumo?: Consumo | null; termos?: Terms | null
  validacao?: ValSummary | null; goRel?: () => void
}) {
  const { rel } = useRelatorio(scan, consumo, termos, validacao, prev)
  const [md, setMd] = useState('')
  const [loading, setLoading] = useState(false)
  const [err, setErr] = useState('')
  useEffect(() => { setMd('') }, [scan])
  async function go() {
    setLoading(true); setErr('')
    const enxuto = (x: any) => { if (!x) return null; const { _ctx, _history, graph, ...r } = x; return r }
    try { setMd((await job<{ markdown: string }>('/api/analyze', { scan: enxuto(scan), manual, anterior: enxuto(prev), consumo, termos, validacao })).markdown) }
    catch (e: any) { setErr(e.message) } finally { setLoading(false) }
  }
  return (
    <div className="plan">
      <div className="plan-hero">
        <div className="plan-icon"><GenieMark size={30} /></div>
        <div>
          <h3>Plano para a Unity Ontology</h3>
          <p>A IA lê o scan, o checklist, a matriz de esforço e resultado, a evolução desde o scan anterior e o que Termos e
            Validação acharam, e propõe o domínio e o KPI piloto, os ganhos rápidos e as ações em ordem, como recomenda o guia:
            um domínio por vez, endurecendo o que precisa estar certo.</p>
        </div>
        <button className="btn btn-lava" id="analyze" data-tour="plano-gerar" onClick={go} disabled={loading}>
          {loading ? <Loader2 size={16} className="spin" /> : <GenieMark size={16} color="#fff" />} {md ? 'Gerar de novo' : 'Gerar plano'}
        </button>
      </div>
      {rel && (
        <div className="plan-ctx">
          <EvolucaoCard ev={rel.evolucao} />
          <div className="card rel-matriz-card">
            <div className="card-kicker">Esforço e resultado <small>o que traz resultado mais rápido com menos esforço</small>
              {goRel && <button className="link-btn" onClick={goRel}>ver as ações</button>}</div>
            <Matriz rel={rel} compacta onPick={() => goRel?.()} />
          </div>
        </div>
      )}
      {err && <div className="err">{err}</div>}
      {loading && <div className="shimmer-list">{[0, 1, 2, 3].map((i) => <div key={i} className="shimmer tall" />)}</div>}
      {md && <div className="md" id="ia-out" data-tour="plano" dangerouslySetInnerHTML={{ __html: mdToHtml(md) }} />}
    </div>
  )
}

// ------------------------------------------------------------ checklist manual

const MANUAL_KEY = 'owb-manual'
export function loadManual(): Record<string, string> {
  try { return JSON.parse(localStorage.getItem(MANUAL_KEY) || '{}') } catch { return {} }
}

export function Checklist({ items, onChange }: { items: Manual[]; onChange: (m: Record<string, string>) => void }) {
  const [ans, setAns] = useState(loadManual)
  const set = (id: string, v: string) => {
    const next = { ...ans, [id]: v }
    setAns(next); localStorage.setItem(MANUAL_KEY, JSON.stringify(next)); onChange(next)
  }
  return (
    <div className="manual">
      <p className="lead">Itens do guia que não têm API pública para verificar. Domains e Pages só aparecem aqui quando a API do Discover
        não respondeu; senão viram os checks L2.5 e L2.6. As respostas ficam no seu navegador e entram no plano com IA.</p>
      {items.map((m) => (
        <div className="man" key={m.id}>
          <span className="cid">{m.id}<small>camada {m.layer}</small></span>
          <div><b>{m.title}</b><p>{m.practice}</p></div>
          <div className="seg">
            {['sim', 'parcial', 'não', 'não sei'].map((v) => (
              <button key={v} className={ans[m.id] === v ? 'on' : ''} onClick={() => set(m.id, v)}>{v}</button>
            ))}
          </div>
        </div>
      ))}
    </div>
  )
}

// ------------------------------------------------------------ progresso do scan

const STEPS = [
  ['Unity Catalog', 'tabelas, colunas, comentários e tags (tabela, schema e catálogo)'],
  ['Constraints', 'chaves primárias e estrangeiras'],
  ['Privilégios', 'grants, máscaras, filtros e ABAC'],
  ['Governed tags', 'políticas de tag da conta'],
  ['Discover', 'Domains e Pages publicados'],
  ['Lineage', 'quem consome cada tabela em 90 dias'],
  ['Query history', 'o que o Genie consultou em 14 dias'],
  ['Audit', 'feedback, avaliação, Genie de dashboard e lixeira'],
  ['Genie Agents', 'instruções, exemplos e benchmarks'],
  ['Metric Views', 'medidas, sinônimos e formatos'],
]

export function ScanProgress({ startedAt }: { startedAt: number }) {
  const [now, setNow] = useState(Date.now())
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 400); return () => clearInterval(t) }, [])
  const sec = (now - startedAt) / 1000
  const done = Math.min(STEPS.length - 1, Math.floor(sec / 6.5))
  return (
    <div className="progress-card" id="scan-progress">
      <div className="progress-head">
        <OntologyMark size={44} animated />
        <div><h3>Lendo o domínio</h3><p>Com a identidade de quem está logado · {Math.round(sec)} s</p></div>
      </div>
      <div className="steps">
        {STEPS.map(([t, d], i) => (
          <div key={t} className={`step ${i < done ? 'done' : i === done ? 'now' : ''}`}>
            {i < done ? <CheckCircle2 size={17} /> : i === done ? <Loader2 size={17} className="spin" /> : <Circle size={17} />}
            <span><b>{t}</b><small>{d}</small></span>
          </div>
        ))}
      </div>
    </div>
  )
}

// ------------------------------------------------------------ toasts

export interface Toast { id: number; msg: string; tone: 'ok' | 'bad' }
export function Toasts({ items }: { items: Toast[] }) {
  return (
    <div className="toasts">
      {items.map((t) => (
        <div key={t.id} className={`toast ${t.tone}`}>
          {t.tone === 'ok' ? <CheckCircle2 size={16} /> : <XCircle size={16} />} {t.msg}
        </div>
      ))}
    </div>
  )
}
