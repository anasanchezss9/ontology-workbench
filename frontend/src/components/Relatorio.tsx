import { ArrowDownRight, ArrowUpRight, CheckCircle2, Circle, ClipboardCopy, Download, FileText, Loader2, TriangleAlert, Wand2 } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { Consumo, Scan, Terms, ValSummary, api } from '../api'

export interface Acao {
  id: string; origem: string; camada: number | null; titulo: string; acao: string; porque: string; evidencia: string[]
  esforco: 1 | 2 | 3; valor: 1 | 2 | 3; dono: string; nota: number | null
  quadrante: 'ganho_rapido' | 'estrategico' | 'ajuste' | 'depois'; no_app: boolean; evolucao?: '' | 'novo' | 'melhorou'
}
interface EvItem { id: string; titulo: string; antes?: number; agora?: number; nota?: number }
export interface Evolucao {
  feito: EvItem[]; melhorou: EvItem[]; piorou: EvItem[]; novo: EvItem[]; pendente: EvItem[]
  nota_antes: number | null; nota_agora: number | null; progresso: number | null
}
export interface Rel {
  acoes: Acao[]; matriz: { id: Acao['quadrante']; titulo: string; sub: string; acoes: string[] }[]; markdown: string
  evolucao: Evolucao | null
}

/** Busca o relatório (ações, matriz e evolução) a partir do que já rodou na sessão. */
export function useRelatorio(scan: Scan, consumo: Consumo | null, termos: Terms | null, validacao: ValSummary | null, prev: Scan | null) {
  const [rel, setRel] = useState<Rel | null>(null)
  const [err, setErr] = useState('')
  const [loading, setLoading] = useState(false)
  useEffect(() => {
    let vivo = true
    setLoading(true); setErr('')
    const enxuto = (x: any) => { if (!x) return null; const { _ctx, _history, graph, ...r } = x; return r }
    api<Rel>('/api/relatorio', { scan: enxuto(scan), anterior: enxuto(prev), consumo, termos, validacao })
      .then((r) => { if (vivo) setRel(r) }).catch((e) => vivo && setErr(e.message)).finally(() => vivo && setLoading(false))
    return () => { vivo = false }
  }, [scan, consumo, termos, validacao, prev])
  return { rel, err, loading }
}

const pct = (x?: number) => (x == null ? '—' : Math.round(x * 100))

/** O que já foi feito e o que falta, desde o scan anterior com os mesmos schemas. */
export function EvolucaoCard({ ev }: { ev: Evolucao | null }) {
  if (!ev) {
    return (
      <div className="card rel-evo vazio" id="rel-evolucao">
        <div className="card-kicker">Evolução <small>o que já foi feito e o que falta</small></div>
        <p className="muted">Este scan é a linha de base. Aplique as ações do quadrante "Comece por aqui" e rode o scan de novo com os
          mesmos schemas: aqui aparece o que foi feito, o que melhorou e o que ainda falta.</p>
      </div>
    )
  }
  const d = ev.nota_antes != null && ev.nota_agora != null ? ev.nota_agora - ev.nota_antes : null
  const grupo = (titulo: string, itens: EvItem[], cls: string, Icon: any) => itens.length > 0 && (
    <div className={`evo-grupo ${cls}`}>
      <b><Icon size={13} /> {titulo} <span>{itens.length}</span></b>
      <ul>{itens.slice(0, 6).map((x) => <li key={x.id}>{x.id} · {x.titulo}{x.antes != null && <small> {pct(x.antes)} → {pct(x.agora)}</small>}</li>)}
        {itens.length > 6 && <li className="mais">+ {itens.length - 6}</li>}</ul>
    </div>
  )
  return (
    <div className="card rel-evo" id="rel-evolucao">
      <div className="card-kicker">Evolução desde o scan anterior <small>o que já foi feito e o que falta</small></div>
      <div className="evo-topo">
        {d != null && <div className="evo-nota"><span>{ev.nota_antes}</span> → <b>{ev.nota_agora}</b>
          <em className={d >= 0 ? 'up' : 'down'}>{d >= 0 ? '+' : ''}{d} pts</em></div>}
        <div className="evo-barra" title="checks feitos sobre feitos + pendentes">
          <div style={{ width: `${ev.progresso ?? 0}%` }} />
          <span>{ev.feito.length} feito(s) · {ev.pendente.length} faltando{ev.progresso != null ? ` · ${ev.progresso}%` : ''}</span>
        </div>
      </div>
      <div className="evo-grupos">
        {grupo('Feito', ev.feito, 'ok', CheckCircle2)}
        {grupo('Melhorou', ev.melhorou, 'up', ArrowUpRight)}
        {grupo('Piorou', ev.piorou, 'down', ArrowDownRight)}
        {grupo('Problema novo', ev.novo, 'down', TriangleAlert)}
      </div>
      {!ev.feito.length && !ev.melhorou.length && !ev.piorou.length && !ev.novo.length &&
        <p className="muted">Nada mudou desde o scan anterior.</p>}
    </div>
  )
}

/** Matriz 2x2 de esforço e resultado; clicar num quadrante filtra (se onPick vier). */
export function Matriz({ rel, filtro, onPick, compacta }: { rel: Rel; filtro?: Acao['quadrante'] | null; onPick?: (q: Acao['quadrante'] | null) => void; compacta?: boolean }) {
  const porQ = (q: Acao['quadrante']) => rel.acoes.filter((a) => a.quadrante === q)
  return (
    <div className="rel-matriz" id={compacta ? 'plan-matriz' : 'rel-matriz'}>
      <span className="eixo-y">resultado ↑</span>
      <div className="rel-grade">
        {GRADE.map((q) => {
          const m = rel.matriz.find((x) => x.id === q)!
          const itens = porQ(q)
          return (
            <button key={q} className={`rel-q q-${q} ${filtro === q ? 'sel' : ''} ${compacta ? 'compacta' : ''}`} data-q={q}
              onClick={() => onPick?.(filtro === q ? null : q)}>
              <span className="rel-q-head"><b>{m.titulo}</b><small>{m.sub}</small><em>{itens.length}</em></span>
              <ul>{itens.slice(0, compacta ? 3 : 4).map((a) => <li key={a.origem + a.id}>{a.titulo}</li>)}
                {itens.length > (compacta ? 3 : 4) && <li className="mais">+ {itens.length - (compacta ? 3 : 4)}</li>}</ul>
            </button>
          )
        })}
      </div>
      <span className="eixo-x">esforço →</span>
    </div>
  )
}

const NIVEL = ['', 'baixo', 'médio', 'alto']
// Disposição da matriz: resultado alto em cima, esforço baixo à esquerda.
const GRADE: Acao['quadrante'][] = ['ganho_rapido', 'estrategico', 'ajuste', 'depois']

export default function Relatorio({ scan, prev, consumo, termos, validacao, onFix, goTab }: {
  scan: Scan; prev: Scan | null; consumo: Consumo | null; termos: Terms | null; validacao: ValSummary | null
  onFix: (checkId: string) => void; goTab: (t: 'cons' | 'termos' | 'val') => void
}) {
  const { rel, err, loading } = useRelatorio(scan, consumo, termos, validacao, prev)
  const [filtro, setFiltro] = useState<Acao['quadrante'] | null>(null)
  const [copiado, setCopiado] = useState(false)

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

  return (
    <div className="rel" id="relatorio">
      <div className="card rel-head">
        <div className="rel-intro">
          <FileText size={26} />
          <div>
            <h3>Relatório de ações sugeridas</h3>
            <p>Tudo o que o app encontrou, numa lista só, com o que fazer, por quê, onde e quem cuida. A matriz separa o que tem
              pouco esforço e muito resultado, para começar, e a evolução mostra o que já foi feito. Baixe o arquivo e leve para a IA que vocês usam montar o plano.</p>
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
          <EvolucaoCard ev={rel.evolucao} />
          <div className="card rel-matriz-card">
            <div className="card-kicker">Matriz de esforço e resultado <small>o que traz resultado mais rápido para a Unity Ontology com menos
              esforço; clique num quadrante para filtrar a lista</small></div>
            <Matriz rel={rel} filtro={filtro} onPick={setFiltro} />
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
                    <span className={`rel-pill v${a.valor}`}>resultado {NIVEL[a.valor]}</span>
                    {a.evolucao === 'novo' && <span className="rel-pill evo-novo">novo desde o scan anterior</span>}
                    {a.evolucao === 'melhorou' && <span className="rel-pill evo-up">melhorou</span>}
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
            <p className="muted rel-nota">Esforço e resultado são estimativas do app por tipo de ação e caem um nível quando o check já está quase ok.
              Ajustem à realidade de vocês. Em produção, mudanças passam pela esteira, não pelo botão Aplicar.</p>
          </div>
        </>
      )}
      {loading && rel && <div className="rel-loading"><Loader2 size={14} className="spin" /> atualizando…</div>}
    </div>
  )
}
