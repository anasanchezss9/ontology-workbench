import { BadgeCheck, BookOpen, CheckCircle2, CircleHelp, ClipboardList, Code2, ExternalLink, FolderOpen, History as HistoryIcon, Loader2, Plus, Table2, Trash2, TriangleAlert, User, XCircle } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { Config, Scan, ValHistory, ValMeta, ValResult, ValSummary, api, job, scoreTone } from '../api'
import AssetPicker, { AssetItem } from './AssetPicker'
import { ago, when } from './History'
import { GenieMark } from './Marks'

const MAX_QUESTIONS = 15

const VERDICT: Record<string, { label: string; cls: string; Icon: any }> = {
  igual: { label: 'Certo', cls: 'ok', Icon: CheckCircle2 },
  fonte_errada: { label: 'Não usou o asset esperado', cls: 'falha', Icon: XCircle },
  sem_fonte_oficial: { label: 'Acertou sem fonte oficial', cls: 'parcial', Icon: TriangleAlert },
  diferente: { label: 'Valor diverge do gabarito', cls: 'falha', Icon: XCircle },
  sem_sql: { label: 'Não chegou a uma resposta', cls: 'falha', Icon: XCircle },
  erro: { label: 'Erro', cls: 'falha', Icon: XCircle },
  sem_gabarito: { label: 'Sem gabarito', cls: 'sem_acesso', Icon: CircleHelp },
}
const AGENT_VERDICT: Record<string, string> = { igual: 'Confere com o gabarito', sem_sql: 'Genie não gerou SQL' }

const FLAG: Record<string, { label: string; cls: string }> = {
  escopo: { label: 'Fonte: domínio avaliado', cls: 'ok' },
  fora: { label: 'Fonte: fora do domínio avaliado', cls: 'falha' },
  bruta: { label: 'Fonte: camada bruta', cls: 'falha' },
  desconhecida: { label: 'Fonte não identificada', cls: 'sem_acesso' },
}
const CERT: Record<string, string> = { certified: 'certificada', deprecated: 'depreciada' }

type Q = { question: string; expected_sql: string; expected_assets: string[] }
const vazia = (): Q => ({ question: '', expected_sql: '', expected_assets: [] })

function SourceIcon({ type }: { type: string }) {
  if (type === 'agente') return <GenieMark size={12} />
  if (type === 'tabela') return <Table2 size={12} />
  return <BookOpen size={12} />
}

// Rodada anterior comparável: mesmo alvo, mesmo Genie Agent e mesmas perguntas.
function previousRun(meta: ValMeta, items: ValMeta[]): ValMeta | undefined {
  return items.find((h) => h.id !== meta.id && h.target === meta.target && (h.space_id || '') === (meta.space_id || '') &&
    h.summary.question_set === meta.summary.question_set && h.created_at < meta.created_at)
}

function RunDelta({ meta, before }: { meta: ValMeta; before: ValMeta }) {
  const prev = new Map(before.summary.verdicts)
  const fixed = meta.summary.verdicts.filter(([q, v]) => v === 'igual' && prev.has(q) && prev.get(q) !== 'igual').map(([q]) => q)
  const broke = meta.summary.verdicts.filter(([q, v]) => v !== 'igual' && prev.get(q) === 'igual').map(([q]) => q)
  const d = meta.accuracy != null && before.accuracy != null ? meta.accuracy - before.accuracy : null
  return (
    <div className="val-delta">
      {d != null && <span className={`mini-delta ${d > 0 ? 'up' : d < 0 ? 'down' : ''}`}>{d > 0 ? '+' : ''}{d} pontos</span>}
      <span>em relação à rodada de {when(before.created_at)}, com as mesmas perguntas.</span>
      {fixed.length > 0 && <div><b>Passou a acertar:</b> {fixed.join(' · ')}</div>}
      {broke.length > 0 && <div><b>Passou a errar:</b> {broke.join(' · ')}</div>}
      {!fixed.length && !broke.length && <div>Nenhuma pergunta mudou de resultado.</div>}
    </div>
  )
}

function demoQuestions(cfg: Config, scan: Scan): Q[] {
  const estoque = scan.scope.map((s) => s.schema).find((s) => s.endsWith('_estoque'))
  if (estoque) {
    return [
      { question: 'Qual era o estoque disponível total da Bela Raiz em 31 de outubro de 2026?',
        expected_assets: [`${estoque}.estoque_diario`, `${estoque}.mv_estoque`, 'genie:Bela Raiz · Estoque'],
        expected_sql: `SELECT SUM(qtd_disponivel) FROM ${estoque}.estoque_diario WHERE data = DATE'2026-10-31'` },
      { question: 'Qual foi a taxa de ruptura de estoque da Bela Raiz em outubro de 2026?',
        expected_assets: [`${estoque}.mv_estoque`, 'genie:Bela Raiz · Estoque'],
        expected_sql: `SELECT ROUND(100 * COUNT_IF(sortimento_ativo AND qtd_disponivel < estoque_minimo) / COUNT_IF(sortimento_ativo), 2) FROM ${estoque}.estoque_diario WHERE data BETWEEN DATE'2026-10-01' AND DATE'2026-10-31'` },
      { question: 'Quais as 3 lojas da Bela Raiz com maior taxa de ruptura de estoque em outubro de 2026?',
        expected_assets: [`${estoque}.mv_estoque`, 'genie:Bela Raiz · Estoque'], expected_sql: '' },
    ]
  }
  const ouro = cfg.default_schemas.find((s) => s.endsWith('_ouro'))
  if (!ouro) return []
  const agente = cfg.default_space ? [`genie:${cfg.default_space}`] : []
  return [
    { question: 'Qual a receita líquida do ciclo C10/2026?', expected_assets: [`${ouro}.fato_pedidos`, ...agente],
      expected_sql: `SELECT round(SUM(valor_liquido), 2) FROM ${ouro}.fato_pedidos WHERE ciclo = 'C10/2026' AND status = 'FATURADO'` },
    { question: 'Quantas consultoras fizeram pedido em outubro de 2026?', expected_assets: [`${ouro}.fato_pedidos`, ...agente],
      expected_sql: `SELECT COUNT(DISTINCT id_consultora) FROM ${ouro}.fato_pedidos WHERE dt_pedido BETWEEN '2026-10-01' AND '2026-10-31' AND status = 'FATURADO'` },
    { question: 'Qual a receita líquida por região em 2026?', expected_assets: [`${ouro}.fato_pedidos`, ...agente],
      expected_sql: `SELECT r.regiao, round(SUM(f.valor_liquido), 2) FROM ${ouro}.fato_pedidos f JOIN ${ouro}.dim_regiao r ON f.id_regiao = r.id_regiao WHERE f.status = 'FATURADO' GROUP BY r.regiao` },
    { question: 'Qual a meta total do ciclo C05/2026?', expected_assets: [`${ouro}.fato_metas_ciclo`, `${ouro}.mv_metas`, ...agente],
      expected_sql: `SELECT SUM(meta_valor) FROM ${ouro}.fato_metas_ciclo WHERE ciclo = 'C05/2026'` },
  ]
}

export default function Validator({ scan, cfg }: { scan: Scan; cfg: Config }) {
  const [spaces, setSpaces] = useState<{ space_id: string; title: string }[]>([])
  const [target, setTarget] = useState<'one' | 'agent'>('one')
  const [space, setSpace] = useState(cfg.default_space || scan.spaces[0]?.space_id || '')
  const [qs, setQs] = useState<Q[]>([vazia()])
  const [running, setRunning] = useState(false)
  const [prog, setProg] = useState('')
  const [res, setRes] = useState<ValSummary | null>(null)
  const [err, setErr] = useState('')
  const [hist, setHist] = useState<ValHistory | null>(null)
  const [note, setNote] = useState('')

  const loadHist = () => api<ValHistory>('/api/validations').then(setHist).catch(() => setHist(null))
  useEffect(() => {
    api<{ space_id: string; title: string }[]>('/api/spaces').then(setSpaces).catch(() => setSpaces([]))
    if (cfg.history) loadHist()
  }, [])
  const options = new Map<string, string>()
  scan.spaces.forEach((s) => options.set(s.space_id, `${s.title} · no escopo`))
  if (cfg.default_space && !options.has(cfg.default_space)) options.set(cfg.default_space, 'Genie de demo')
  spaces.forEach((s) => { if (!options.has(s.space_id)) options.set(s.space_id, s.title) })

  // Assets que a pergunta pode exigir: Genie Agents do escopo, metric views e tabelas do scan e os outros Genie Agents visíveis.
  const assetItems = useMemo(() => {
    const out = new Map<string, AssetItem>()
    scan.spaces.forEach((s) => out.set(`genie:${s.space_id}`, { id: `genie:${s.space_id}`, name: s.title, schema: 'Genie Agent', group: 'agent_scope' }))
    scan.graph.nodes.filter((n) => n.kind !== 'genie').forEach((n) => out.set(n.id, {
      id: n.id, name: n.name, schema: n.schema, certified: n.certified, deprecated: n.deprecated,
      group: n.type === 'METRIC_VIEW' ? 'mv' : n.kind === 'bruto' ? 'bruto' : 'curado',
    }))
    spaces.forEach((s) => {
      const id = `genie:${s.space_id}`
      if (!out.has(id)) out.set(id, { id, name: s.title, schema: 'Genie Agent', group: 'agent_other' })
    })
    return [...out.values()].sort((a, b) => a.name.localeCompare(b.name, 'pt-BR'))
  }, [scan, spaces])

  async function run() {
    const items = qs.filter((x) => x.question.trim())
    if (!items.length) return
    setRunning(true); setErr(''); setRes(null); setNote('')
    setProg(target === 'one' ? 'Perguntando ao Genie One (cerca de 1 minuto por pergunta, 3 em paralelo)…' : 'Perguntando ao Genie Agent…')
    try {
      setRes(await job('/api/validate', {
        target, space_id: target === 'agent' ? space : '', questions: items,
        scope: scan.scope, scope_spaces: scan.spaces.map((s) => s.space_id),
      }, setProg))
      if (cfg.history) loadHist()
    } catch (e: any) { setErr(e.message) } finally { setRunning(false); setProg('') }
  }

  async function openRun(m: ValMeta) {
    try {
      const v = await api<ValMeta & { result: ValSummary }>(`/api/validations/${m.id}`)
      setTarget(v.target)
      if (v.target === 'agent' && v.space_id) setSpace(v.space_id)
      setRes({ ...v.result, _history: m })
    } catch (e: any) { setErr(e.message) }
  }

  const one = target === 'one'
  // Benchmarks dos Genie Agents do escopo viram perguntas com gabarito; no Genie One, o agente dono é o asset esperado.
  const benchmarks = (scan.benchmarks ?? []).filter((b) => one || b.space_id === space)
  function importBenchmarks() {
    const picked = benchmarks.slice(0, MAX_QUESTIONS)
    setQs(picked.map((b) => ({ question: b.question, expected_sql: b.sql, expected_assets: one ? [`genie:${b.space_id}`] : [] })))
    const semSql = picked.filter((b) => !b.sql).length
    setNote(`${picked.length} benchmark(s) importado(s)${benchmarks.length > MAX_QUESTIONS ? ` (os primeiros ${MAX_QUESTIONS} de ${benchmarks.length})` : ''}` +
      `${semSql ? `; ${semSql} sem SQL de referência ficam sem gabarito de valor` : ''}.`)
  }

  const demo = demoQuestions(cfg, scan)
  const meta = res?._history && 'id' in res._history ? res._history : null
  const before = meta && hist ? previousRun(meta, hist.items) : undefined
  const spaceTitle = (id: string | null) => (id ? (options.get(id) ?? id).replace(' · no escopo', '') : '')
  const upd = (i: number, patch: Partial<Q>) => setQs(qs.map((x, j) => (j === i ? { ...x, ...patch } : x)))
  return (
    <div className="val">
      <div className="val-intro">
        <GenieMark size={26} />
        <div>
          <h3>{one ? 'Perguntas de negócio: o Genie One achou a fonte certa?' : 'Perguntas de negócio com gabarito'}</h3>
          {one
            ? <p>Camada 5 do guia, testada onde o Genie Ontology atua. Para cada pergunta, diga <b>quais assets deveriam responder</b>:
                um Genie Agent, tabelas ou metric views. O app pergunta ao Genie One e confere se ele usou um desses assets,
                se a fonte é oficial (certificada ou o Genie Agent esperado) e, se houver SQL esperado, se o valor confere.</p>
            : <p>O app pergunta ao Genie Agent escolhido, executa o SQL esperado e compara os resultados. Testa só as tabelas que já estão no agente.</p>}
        </div>
      </div>
      <div className="val-tools" data-tour="val-perguntas">
        <div className="seg" id="val-target" data-tour="val-alvo">
          <button className={one ? 'on' : ''} data-target="one" onClick={() => setTarget('one')}>Genie One</button>
          <button className={!one ? 'on' : ''} data-target="agent" onClick={() => setTarget('agent')}>Genie Agent</button>
        </div>
        {!one && (
          <select value={space} onChange={(e) => setSpace(e.target.value)} id="val-space">
            {[...options].map(([id, t]) => <option key={id} value={id}>{t}</option>)}
          </select>
        )}
        {benchmarks.length > 0 && (
          <button className="btn btn-ghost" id="val-bench" onClick={importBenchmarks}
            title="Usa as perguntas de benchmark dos Genie Agents do escopo, com o SQL de referência como gabarito">
            <ClipboardList size={15} /> Importar benchmarks ({benchmarks.length})
          </button>
        )}
        {demo.length > 0 && <button className="btn btn-ghost" id="val-demo" onClick={() => { setQs(demo); setNote('') }}>Carregar perguntas da demo</button>}
        <button className="btn btn-ghost" onClick={() => setQs([...qs, vazia()])}><Plus size={15} /> pergunta</button>
      </div>
      {note && <div className="hint">{note}</div>}
      <div className={`q-grid ${one ? 'q-one' : ''}`}>
        <div className="q-head"><span>Pergunta</span>{one && <span>Assets esperados</span>}<span>{one ? 'SQL esperado (opcional)' : 'SQL esperado (gabarito)'}</span><span /></div>
        {qs.map((q, i) => (
          <div className="q-row" key={i}>
            <textarea rows={2} value={q.question} placeholder="Qual foi a receita do último ciclo?"
              onChange={(e) => upd(i, { question: e.target.value })} />
            {one && <AssetPicker value={q.expected_assets} onChange={(v) => upd(i, { expected_assets: v })} items={assetItems} />}
            <textarea rows={2} className="code light" value={q.expected_sql} placeholder="SELECT …"
              onChange={(e) => upd(i, { expected_sql: e.target.value })} />
            <button className="icon-btn" onClick={() => setQs(qs.filter((_, j) => j !== i))}><Trash2 size={15} /></button>
          </div>
        ))}
      </div>
      <div className="val-run" data-tour="val-rodar">
        <button className="btn btn-lava" id="val-run" onClick={run} disabled={running}>
          {running ? <Loader2 size={16} className="spin" /> : <GenieMark size={16} color="#fff" />}
          {one ? ' Validar no Genie One' : ' Validar no Genie Agent'}
        </button>
        {prog && <span className="muted">{prog}</span>}
      </div>
      {err && <div className="err">{err}</div>}
      {res && (
        <div className="val-out" id="val-out">
          <div className="acc" data-tour="val-resultado">
            <div className={`acc-ring t-${scoreTone(res.accuracy)}`} style={{ ['--p' as any]: `${res.accuracy ?? 0}%` }}>
              <span>{res.accuracy ?? '—'}%</span>
            </div>
            <div>
              {res.target === 'one' ? <>
                <b>Acerto no Genie One</b>
                <div className="acc-stats">
                  {!!res.assets_total && <span><b>{res.assets_ok}/{res.assets_total}</b> usaram o asset esperado</span>}
                  <span><b>{res.official_ok}/{res.results.length}</b> com fonte oficial</span>
                  {!!res.value_total && <span><b>{res.value_ok}/{res.value_total}</b> com o valor do gabarito</span>}
                </div>
                <p>Errou a fonte? É o Genie Ontology escolhendo outra: certifique a tabela certa e deprecie as concorrentes;
                  medida com regra de negócio vai para uma Metric View; termo vai para uma Page; e um Genie Agent do domínio
                  dá ao Genie One um lugar oficial para perguntar.</p>
              </> : <>
                <b>Acurácia contra o gabarito</b>
                <p>{res.results.filter((r) => r.verdict === 'igual').length} de {res.results.length} pergunta(s) conferem.
                  Divergiu? Corrija na camada certa: termo → Page; medida → Metric View; fonte → metadados e certificação;
                  específico do agente → instruções e SQL de exemplo.</p>
              </>}
              {meta && before && <RunDelta meta={meta} before={before} />}
              {res._history && 'error' in res._history && <div className="hint">{res._history.error}</div>}
            </div>
          </div>
          {res.results.map((r, i) => {
            const v = VERDICT[r.verdict] ?? VERDICT.erro
            const label = r.target === 'agent' ? AGENT_VERDICT[r.verdict] ?? v.label : v.label
            return (
              <div className="conv" key={i} style={{ animationDelay: `${i * 120}ms` }}>
                <div className="bubble user"><User size={14} /> {r.question}</div>
                <div className={`bubble genie v-${v.cls}`}>
                  <div className="bubble-top"><GenieMark size={15} /> <b>{r.target === 'one' ? 'Genie One' : 'Genie Agent'}</b>
                    <span className={`pill st-${v.cls}`}><v.Icon size={12} /> {label}</span>
                    {r.target !== 'one' && r.source_flag && <span className={`pill st-${FLAG[r.source_flag].cls}`}>{FLAG[r.source_flag].label}</span>}
                    {r.deep_link && <a className="deep" href={r.deep_link} target="_blank" rel="noreferrer"><ExternalLink size={12} /> abrir no Genie One</a>}
                  </div>
                  <div className="verdict-detail">{r.detail}</div>
                  {r.assets && r.assets.length > 0 && (
                    <div className="src-row"><small>Esperado</small>
                      {r.assets.map((a, k) => (
                        <span key={k} className={`src ${a.used ? 'src-curado' : 'src-fora'}`} title={a.asset}>
                          {a.used ? <CheckCircle2 size={12} /> : <XCircle size={12} />} {a.label}
                          {a.via && <small>pelo agente {a.via}</small>}
                        </span>
                      ))}
                    </div>
                  )}
                  {r.sources && r.sources.length > 0 && (
                    <div className="src-row"><small>Usou</small>
                      {r.sources.map((s, k) => (
                        <span key={k} className={`src ${s.cert === 'deprecated' ? 'src-fora' : s.cert === 'certified' || s.type === 'agente' ? 'src-curado' : ''}`} title={s.name}>
                          <SourceIcon type={s.type} /> {s.type === 'tabela' ? s.label.split('.').pop() : s.label}
                          {s.cert === 'certified' && <BadgeCheck size={12} className="cert-ok" />}
                          {s.cert && <small>{CERT[s.cert] ?? s.cert}</small>}
                          {s.type === 'tabela' && !s.cert && <small>sem selo</small>}
                        </span>
                      ))}
                    </div>
                  )}
                  {r.genie_text && <div className="genie-text">{r.genie_text.split('\n').filter((l) => !l.trim().startsWith('|')).join('\n')
                    .replace(/\*\*/g, '').replace(/\[([^\]]+)\]\([^)]+\)/g, '$1').replace(/^#+\s*/gm, '').slice(0, 420)}</div>}
                  {r.genie_sql && (
                    <details><summary><Code2 size={13} /> SQL que o {r.target === 'one' ? 'Genie One' : 'Genie Agent'} rodou</summary><pre className="code">{r.genie_sql}</pre></details>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      )}
      {hist?.enabled && (
        <div className="card val-hist" id="val-hist">
          <div className="card-kicker"><HistoryIcon size={14} /> Validações anteriores <small>só você vê as suas</small></div>
          {hist.error && <div className="err">Não foi possível ler o histórico: {hist.error}</div>}
          {!hist.items.length && !hist.error && <div className="empty">Nenhuma validação salva ainda. As próximas ficam guardadas aqui.</div>}
          {hist.items.length > 0 && (
            <table className="hist-table">
              <thead><tr><th>Quando</th><th>Onde</th><th>Perguntas</th><th>Acerto</th><th>Mudança</th><th /></tr></thead>
              <tbody>
                {hist.items.slice(0, 12).map((h) => {
                  const prev = previousRun(h, hist.items)
                  const d = prev && h.accuracy != null && prev.accuracy != null ? h.accuracy - prev.accuracy : null
                  const tone = scoreTone(h.accuracy)
                  return (
                    <tr key={h.id} className={meta?.id === h.id ? 'on' : ''}>
                      <td><b>{when(h.created_at)}</b><small>{ago(h.created_at)}</small></td>
                      <td>{h.target === 'one' ? 'Genie One' : <>Genie Agent<small>{spaceTitle(h.space_id)}</small></>}</td>
                      <td>{h.questions}</td>
                      <td><span className={`pill st-${tone === 'na' ? 'sem_acesso' : tone}`}>{h.accuracy ?? '–'}%</span></td>
                      <td>{d == null ? <small>{prev ? '–' : 'primeira com estas perguntas'}</small>
                        : <span className={`mini-delta ${d > 0 ? 'up' : d < 0 ? 'down' : ''}`}>{d > 0 ? '+' : ''}{d} pontos</span>}</td>
                      <td><div className="hist-actions">
                        <button className="btn btn-navy sm" onClick={() => openRun(h)} disabled={meta?.id === h.id}>
                          <FolderOpen size={14} /> {meta?.id === h.id ? 'Aberta' : 'Abrir'}
                        </button>
                      </div></td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          )}
        </div>
      )}
    </div>
  )
}
