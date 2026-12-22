import { CheckCircle2, Circle, ClipboardCopy, Download, FileText, Loader2, Wand2 } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { Consumo, Scan, Terms, ValSummary, api } from '../api'

export interface Acao {
  id: string; origem: string; camada: number | null; titulo: string; acao: string; porque: string; evidencia: string[]
  esforco: 1 | 2 | 3; valor: 1 | 2 | 3; dono: string; nota: number | null
  quadrante: 'ganho_rapido' | 'estrategico' | 'ajuste' | 'depois'; no_app: boolean
}
interface Rel { acoes: Acao[]; matriz: { id: Acao['quadrante']; titulo: string; sub: string; acoes: string[] }[]; markdown: string }

const NIVEL = ['', 'baixo', 'médio', 'alto']
// Disposição da matriz: valor alto em cima, esforço baixo à esquerda.
const GRADE: Acao['quadrante'][] = ['ganho_rapido', 'estrategico', 'ajuste', 'depois']

export default function Relatorio({ scan, consumo, termos, validacao, onFix, goTab }: {
  scan: Scan; consumo: Consumo | null; termos: Terms | null; validacao: ValSummary | null
  onFix: (checkId: string) => void; goTab: (t: 'cons' | 'termos' | 'val') => void
}) {
  const [rel, setRel] = useState<Rel | null>(null)
  const [err, setErr] = useState('')
  const [loading, setLoading] = useState(false)
  const [filtro, setFiltro] = useState<Acao['quadrante'] | null>(null)
  const [copiado, setCopiado] = useState(false)

  useEffect(() => {
    let vivo = true
    setLoading(true); setErr('')
    const { _ctx, _history, graph, ...enxuto } = scan as any
    api<Rel>('/api/relatorio', { scan: enxuto, consumo, termos, validacao })
      .then((r) => { if (vivo) setRel(r) }).catch((e) => vivo && setErr(e.message)).finally(() => vivo && setLoading(false))
    return () => { vivo = false }
  }, [scan, consumo, termos, validacao])

  const lista = useMemo(() => (rel?.acoes ?? []).filter((a) => !filtro || a.quadrante === filtro), [rel, filtro])

  function baixar() {
    if (!rel) return
    const blob = new Blob([rel.markdown], { type: 'text/markdown;charset=utf-8' })
    const a = document.createElement('a')
    const escopo = scan.scope.map((s) => s.schema.split('.').pop()).join('-').slice(0, 60) || 'escopo'
    a.href = URL.createObjectURL(blob); a.download = `plano-ontology-${escopo}-${new Date().toISOString().slice(0, 10)}.md`
    a.click(); URL.revokeObjectURL(a.href)
  }
  async function copiar() {
    if (!rel) return
    await navigator.clipboard.writeText(rel.markdown)
    setCopiado(true); setTimeout(() => setCopiado(false), 2500)
  }

  const fontes: [string, boolean, (() => void) | null][] = [
    ['Scan do domínio', true, null],
    ['Workspace de consumo', !!consumo, () => goTab('cons')],
    ['Termos na Ontology', !!termos, () => goTab('termos')],
    ['Validação no Genie', !!validacao, () => goTab('val')],
  ]
  const porQ = (q: Acao['quadrante']) => (rel?.acoes ?? []).filter((a) => a.quadrante === q)

  return (
    <div className="rel" id="relatorio">
      <div className="card rel-head">
        <div className="rel-intro">
          <FileText size={26} />
          <div>
            <h3>Relatório de ações sugeridas</h3>
            <p>Tudo o que o app encontrou, numa lista só, com o que fazer, por quê, onde e quem cuida. A matriz separa o que tem
              pouco esforço e muito valor, para começar. Baixe o arquivo e leve para a IA que vocês usam montar o plano.</p>
          </div>
          <div className="rel-btns">
            <button className="btn btn-ghost" id="rel-copiar" onClick={copiar} disabled={!rel}><ClipboardCopy size={15} /> {copiado ? 'Copiado' : 'Copiar'}</button>
            <button className="btn btn-lava" id="rel-baixar" onClick={baixar} disabled={!rel}><Download size={15} /> Baixar relatório (.md)</button>
          </div>
        </div>
        <div className="rel-fontes" id="rel-fontes">
          {fontes.map(([t, ok, go]) => (
            <span key={t} className={`rel-fonte ${ok ? 'on' : ''}`}>
              {ok ? <CheckCircle2 size={14} /> : <Circle size={14} />} {t}
              {!ok && go && <button className="link-btn" onClick={go}>rodar</button>}
            </span>
          ))}
          <small>O relatório junta o que já rodou nesta sessão; rode as outras abas para incluir.</small>
        </div>
      </div>

      {err && <div className="err">{err}</div>}
      {loading && !rel && <div className="shimmer-list">{[0, 1, 2].map((i) => <div key={i} className="shimmer tall" />)}</div>}

      {rel && (
        <>
          <div className="card rel-matriz-card">
            <div className="card-kicker">Matriz de esforço e valor <small>clique num quadrante para filtrar a lista</small></div>
            <div className="rel-matriz" id="rel-matriz">
              <span className="eixo-y">valor ↑</span>
              <div className="rel-grade">
                {GRADE.map((q) => {
                  const m = rel.matriz.find((x) => x.id === q)!
                  const itens = porQ(q)
                  return (
                    <button key={q} className={`rel-q q-${q} ${filtro === q ? 'sel' : ''}`} data-q={q} onClick={() => setFiltro(filtro === q ? null : q)}>
                      <span className="rel-q-head"><b>{m.titulo}</b><small>{m.sub}</small><em>{itens.length}</em></span>
                      <ul>{itens.slice(0, 4).map((a) => <li key={a.origem + a.id}>{a.titulo}</li>)}{itens.length > 4 && <li className="mais">+ {itens.length - 4}</li>}</ul>
                    </button>
                  )
                })}
              </div>
              <span className="eixo-x">esforço →</span>
            </div>
          </div>

          <div className="card">
            <div className="card-kicker">{filtro ? rel.matriz.find((x) => x.id === filtro)!.titulo : 'Todas as ações'} <small>{lista.length} ação(ões), da mais urgente para a menos</small>
              {filtro && <button className="link-btn" onClick={() => setFiltro(null)}>ver todas</button>}</div>
            {!lista.length && <p className="muted">Nenhuma ação neste quadrante.</p>}
            <div className="rel-lista" id="rel-lista">
              {lista.map((a, i) => (
                <div key={a.origem + a.id} className={`rel-acao q-${a.quadrante}`}>
                  <div className="rel-acao-head">
                    <span className="rel-n">{i + 1}</span>
                    <b>{a.titulo}</b>
                    <span className="rel-tag">{a.origem}{a.origem === 'Scan' ? ` · ${a.id}` : ''}</span>
                    {a.nota != null && <span className="rel-tag">nota {Math.round(a.nota * 100)}</span>}
                    <span className={`rel-pill e${a.esforco}`}>esforço {NIVEL[a.esforco]}</span>
                    <span className={`rel-pill v${a.valor}`}>valor {NIVEL[a.valor]}</span>
                  </div>
                  <p><b>O que fazer:</b> {a.acao || 'veja o detalhe no app.'}</p>
                  {a.porque && <p className="muted"><b>Por quê:</b> {a.porque}</p>}
                  {a.evidencia.length > 0 && <p className="muted"><b>Onde:</b> {a.evidencia.join('; ')}</p>}
                  <div className="rel-acao-foot">
                    <span>Dono sugerido: <b>{a.dono}</b></span>
                    {a.no_app && <button className="btn btn-ghost sm" onClick={() => onFix(a.id)}><Wand2 size={13} /> Ver proposta no Corrigir</button>}
                  </div>
                </div>
              ))}
            </div>
            <p className="muted rel-nota">Esforço e valor são estimativas do app por tipo de ação e caem um nível quando o check já está quase ok.
              Ajustem à realidade de vocês. Em produção, mudanças passam pela esteira, não pelo botão Aplicar.</p>
          </div>
        </>
      )}
      {loading && rel && <div className="rel-loading"><Loader2 size={14} className="spin" /> atualizando…</div>}
    </div>
  )
}
