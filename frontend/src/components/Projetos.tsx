import { ArrowDownRight, ExternalLink, Lightbulb, ArrowLeft, ArrowUpRight, Boxes, CheckCircle2, FolderPlus, Globe2, Layers, Loader2, Lock, Play, Rocket, Trash2, Users, XCircle } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Config, Workspace, api, job } from '../api'
import { WorkspaceBox } from './Consumo'
import { GenieText } from './Validator'

type Modo = 'dominio' | 'lancamento' | 'ambiente'
type Resumo = {
  nota?: number | null; acerto?: number | null; roteamento?: number | null; prontidao?: number | null
  concorrentes?: number; sem_descricao?: number; agentes?: number; perguntas?: number; certas?: number
  com_gabarito?: number; roteadas?: number; com_alvo?: number; elapsed_s?: number; medidas?: number
  versao?: number; perguntas_id?: string
}
type RunMeta = Resumo & { id: string; created_at: string; owner?: string }
type ProjetoItem = {
  id: string; name: string; mode: Modo; modo_label: string; description: string; visibility: 'private' | 'shared'
  owner: string; mine: boolean; execucoes: number; ultima: RunMeta | null; anterior: RunMeta | null; updated_at: string
}
type Pergunta = { question: string; expected_sql?: string; expected_assets?: string[] }
type Cfg = {
  schemas: string[]; spaces: string[]; perguntas: Pergunta[]; workspace_host: string
  desde_dias: number; por_agente: number; amostra: number
}
type Projeto = ProjetoItem & { config: Cfg; historico: RunMeta[] }
type Item = { id: string; label: string; ok: boolean; how: string }
type Agente = { space_id: string; title: string; description: string; create_time: string; nota: number; itens: Item[]; tabelas: string[]; brutas: string[]; n_benchmarks: number }
type Desvio = { sala: string; perguntas: number; pela_sala: number; outras: [string, number][] }
type Grupo = { salas: { space_id: string; title: string; nota: number }[]; tabelas_comuns: string[]; mais_pronta: string }
type Conc = { a: string; b: string; sobreposicao: number; comuns: string[] }
type PRes = {
  question: string; agente?: string; origem?: string; verdict?: string; value_verdict?: string | null; detail?: string
  roteou?: boolean | null; agentes_usados: string[]; deep_link?: string; genie_text?: string; genie_sql?: string; space_id?: string
}
type Copia = { assunto: string; ambientes: string[]; salas: { space_id: string; title: string; nota: number; ambiente: string }[] }
type Execucao = {
  id: string; created_at: string; summary: Resumo; delta?: Record<string, number>
  result: {
    mode: Modo; avisos: string[]; conclusao?: string; acoes?: string[]; agentes?: Agente[]; concorrentes?: Conc[]; grupos?: Grupo[]; copias?: Copia[]; desvios?: Desvio[]; perguntas?: PRes[]
    scan?: { overall: number; layers: { layer: number; name: string; score: number }[]; identity?: string }
    consumo?: { workspace: string; identity: string; score: number; checks: { id: string; title: string; status: string; summary: string }[] }
  }
}

const MODOS: { id: Modo; label: string; Icon: any; pergunta: string; texto: string }[] = [
  { id: 'dominio', label: 'Domínio', Icon: Layers, pergunta: 'Este domínio está pronto para o Genie One?',
    texto: 'Scan das 6 camadas nos schemas do domínio e, se você der perguntas, o acerto do Genie One nelas.' },
  { id: 'lancamento', label: 'Lançamento de Genie Agents', Icon: Rocket, pergunta: 'Lançamos salas novas: o Genie One está usando?',
    texto: 'Prontidão de cada sala nova, salas antigas que competem pelas mesmas tabelas e se o Genie One responde pela sala nova.' },
  { id: 'ambiente', label: 'Ambiente inteiro', Icon: Globe2, pergunta: 'Como está o Genie One no workspace todo?',
    texto: 'Os checks do workspace de consumo, a prontidão de todas as salas visíveis, as concorrentes e uma amostra de roteamento.' },
]
const ICON: Record<Modo, any> = { dominio: Layers, lancamento: Rocket, ambiente: Globe2 }
const METRICAS: { k: keyof Resumo; label: string; sufixo?: string; menor?: boolean; modos: Modo[] }[] = [
  { k: 'nota', label: 'Nota', modos: ['dominio', 'ambiente'] },
  { k: 'prontidao', label: 'Prontidão das salas', modos: ['lancamento', 'ambiente'] },
  { k: 'roteamento', label: 'Respondeu pela sala certa', sufixo: '%', modos: ['lancamento', 'ambiente'] },
  { k: 'acerto', label: 'Número certo', sufixo: '%', modos: ['dominio', 'lancamento', 'ambiente'] },
  { k: 'concorrentes', label: 'Salas que competem', menor: true, modos: ['lancamento'] },
  { k: 'concorrentes', label: 'Assuntos com salas que competem', menor: true, modos: ['ambiente'] },
  { k: 'sem_descricao', label: 'Salas sem descrição', menor: true, modos: ['ambiente'] },
]

// Mesma regra do servidor: só compara a mesma versão de métricas; acerto e roteamento, só com as mesmas perguntas.
function diff(a: Resumo, b: Resumo): Record<string, number> {
  const out: Record<string, number> = {}
  if (!a || !b || a.versao !== b.versao) return out
  const mesmas = !!a.perguntas_id && a.perguntas_id === b.perguntas_id
  for (const k of ['nota', 'acerto', 'roteamento', 'prontidao', 'concorrentes', 'sem_descricao'] as (keyof Resumo)[]) {
    if ((k === 'acerto' || k === 'roteamento') && !mesmas) continue
    const x = a[k], y = b[k]
    if (typeof x === 'number' && typeof y === 'number') out[k] = x - y
  }
  return out
}
const quando = (iso: string) => new Date(iso).toLocaleString('pt-BR', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })
const fmt = (v: number | null | undefined, s = '') => (v === null || v === undefined ? '—' : `${v}${s}`)

function Delta({ v, menor }: { v?: number; menor?: boolean }) {
  if (v === undefined || v === 0) return v === 0 ? <small className="pdelta zero">=</small> : null
  const bom = menor ? v < 0 : v > 0
  return <small className={`pdelta ${bom ? 'up' : 'down'}`}>{v > 0 ? <ArrowUpRight size={12} /> : <ArrowDownRight size={12} />}{v > 0 ? '+' : ''}{v}</small>
}

function Spark({ vals }: { vals: (number | null | undefined)[] }) {
  const pts = vals.map((v, i) => [i, v] as const).filter(([, v]) => typeof v === 'number') as [number, number][]
  if (pts.length < 2) return null
  const w = 120, h = 30, n = Math.max(vals.length - 1, 1)
  const d = pts.map(([i, v], j) => `${j ? 'L' : 'M'}${(i / n) * w},${h - (v / 100) * h}`).join(' ')
  return <svg className="spark" width={w} height={h} viewBox={`-2 -2 ${w + 4} ${h + 4}`}><path d={d} /></svg>
}

function Kpis({ modo, s, delta, historico }: { modo: Modo; s: Resumo; delta?: Record<string, number>; historico?: RunMeta[] }) {
  return (
    <div className="kpis" id="proj-kpis">
      {METRICAS.filter((m) => m.modos.includes(modo)).map((m) => (
        <div key={m.label} className="kpi">
          <small>{m.label}</small>
          <b>{fmt(s[m.k] as number | null, m.sufixo)}</b>
          <Delta v={delta?.[m.k as string]} menor={m.menor} />
          {historico && !m.menor && <Spark vals={historico.map((h) => h[m.k] as number | null)} />}
          {m.k === 'roteamento' && s.com_alvo ? <em>{s.roteadas} de {s.com_alvo} perguntas</em> : null}
          {m.k === 'acerto' && s.com_gabarito ? <em>{s.certas} de {s.com_gabarito} com gabarito{typeof s.roteamento === 'number' && s.roteamento < 100 && s.certas ? ', mesmo vindo de outra sala' : ''}</em> : null}
          {m.k === 'prontidao' && s.agentes ? <em>{modo === 'ambiente' && s.medidas ? `média de ${s.medidas} de ${s.agentes} salas` : `média de ${s.agentes} sala(s)`} · mede o cadastro, não o uso</em> : null}
        </div>
      ))}
    </div>
  )
}

function Novo({ onCriado, onCancelar }: { onCriado: (p: Projeto) => void; onCancelar: () => void }) {
  const [modo, setModo] = useState<Modo>('lancamento')
  const [name, setName] = useState('')
  const [desc, setDesc] = useState('')
  const [schemas, setSchemas] = useState('')
  const [spaces, setSpaces] = useState('')
  const [dias, setDias] = useState(7)
  const [porAgente, setPorAgente] = useState(2)
  const [amostra, setAmostra] = useState(4)
  const [host, setHost] = useState('')
  const [perguntas, setPerguntas] = useState('')
  const [shared, setShared] = useState(false)
  const [err, setErr] = useState('')
  const [salvando, setSalvando] = useState(false)
  const criar = async () => {
    setErr(''); setSalvando(true)
    const ps = perguntas.split('\n').map((l) => l.trim()).filter(Boolean).map((l) => {
      const [question, ...sql] = l.split('|'); return { question: question.trim(), expected_sql: sql.join('|').trim() }
    })
    try {
      onCriado(await api<Projeto>('/api/projetos', {
        name, mode: modo, description: desc, visibility: shared ? 'shared' : 'private',
        config: { schemas, spaces, desde_dias: modo === 'lancamento' ? dias : 0, por_agente: porAgente, amostra, workspace_host: host, perguntas: ps },
      }))
    } catch (e: any) { setErr(e.message) } finally { setSalvando(false) }
  }
  return (
    <div className="card proj-novo" id="proj-novo">
      <div className="card-kicker">Novo projeto de avaliação</div>
      <div className="modos-proj" id="proj-modos">
        {MODOS.map(({ id, label, Icon, pergunta, texto }) => (
          <button key={id} className={`modo-proj ${modo === id ? 'on' : ''}`} data-modo={id} onClick={() => setModo(id)}>
            <Icon size={20} /><b>{label}</b><i>{pergunta}</i><small>{texto}</small>
          </button>
        ))}
      </div>
      <div className="cam-grid">
        <div>
          <label>Nome<input id="proj-nome" value={name} onChange={(e) => setName(e.target.value)} placeholder="Ex.: Lançamento das salas de campanha" /></label>
          <label>Descrição <small>opcional</small><input id="proj-desc" value={desc} onChange={(e) => setDesc(e.target.value)} /></label>
          {modo === 'dominio' && (
            <>
              <label>Schemas do domínio <small>catalogo.schema ou catalogo.*, um por linha</small>
                <textarea id="proj-schemas" rows={3} value={schemas} onChange={(e) => setSchemas(e.target.value)} placeholder={'vendas.ouro\nvendas.bronze'} /></label>
              <label>Genie Agents do domínio <small>opcional</small><input id="proj-spaces" value={spaces} onChange={(e) => setSpaces(e.target.value)} placeholder="01f0…" /></label>
            </>
          )}
          {modo === 'lancamento' && (
            <>
              <label>Genie Agents novos <small>IDs, um por linha; ou deixe em branco e use a janela de dias</small>
                <textarea id="proj-spaces" rows={3} value={spaces} onChange={(e) => setSpaces(e.target.value)} placeholder="01f0…" /></label>
              <div className="cam-row">
                <label>Criados nos últimos<select id="proj-dias" value={dias} onChange={(e) => setDias(Number(e.target.value))}>
                  {[0, 3, 7, 14, 30].map((n) => <option key={n} value={n}>{n ? `${n} dias` : 'só os IDs acima'}</option>)}</select></label>
                <label>Benchmarks por sala<select id="proj-por" value={porAgente} onChange={(e) => setPorAgente(Number(e.target.value))}>
                  {[1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n}</option>)}</select></label>
              </div>
            </>
          )}
          {modo === 'ambiente' && (
            <>
              <label>Workspace de consumo <small>opcional; o token vai só na hora de executar e não é salvo</small>
                <input id="proj-host" value={host} onChange={(e) => setHost(e.target.value)} placeholder="https://<workspace>.cloud.databricks.com (em branco = o do app)" /></label>
              <label>Amostra de roteamento <small>um benchmark de cada uma das salas mais prontas</small>
                <select id="proj-amostra" value={amostra} onChange={(e) => setAmostra(Number(e.target.value))}>
                  {[0, 2, 4, 6, 8, 12].map((n) => <option key={n} value={n}>{n ? `${n} salas` : 'sem amostra'}</option>)}</select></label>
            </>
          )}
        </div>
        <div>
          <label>Perguntas com gabarito <small>opcional; uma por linha: pergunta | SQL do número oficial. Sem elas, o projeto usa os benchmarks das salas</small>
            <textarea id="proj-perguntas" rows={8} className="code light" value={perguntas} onChange={(e) => setPerguntas(e.target.value)}
              placeholder="Qual foi a receita líquida de 2026? | SELECT sum(valor_liquido) FROM …" /></label>
          <label className="share-opt"><input type="checkbox" checked={shared} onChange={(e) => setShared(e.target.checked)} />
            <span>Compartilhar com o time<small>quem abrir o app vê o projeto e as execuções, inclusive as respostas do Genie One; só você altera e executa</small></span></label>
        </div>
      </div>
      {err && <div className="err">{err}</div>}
      <div className="val-run">
        <button className="btn btn-lava" id="proj-criar" onClick={criar} disabled={salvando}><FolderPlus size={16} /> Criar o projeto</button>
        <button className="btn btn-glass" onClick={onCancelar}>Cancelar</button>
      </div>
    </div>
  )
}

function Resultado({ ex, modo, onAbrirDominio, schemas, host }: { ex: Execucao; modo: Modo; onAbrirDominio?: () => void; schemas: string[]; host: string }) {
  const sala = (id: string) => `${host.replace(/\/$/, '')}/genie/rooms/${id}`
  const r = ex.result
  const [aberta, setAberta] = useState<number | null>(null)
  return (
    <div className="proj-res" id="proj-res">
      {r.conclusao && (
        <div className="card conclusao" id="proj-conclusao">
          <div className="card-kicker"><Lightbulb size={13} /> Em resumo</div>
          <p>{r.conclusao}</p>
          {!!r.acoes?.length && (<><b className="acoes-tit">O que pedir ao time</b><ol>{r.acoes.map((a, i) => <li key={i}>{a}</li>)}</ol></>)}
        </div>
      )}
      {r.avisos?.map((a, i) => <div key={i} className="how impact">{a}</div>)}
      {r.scan && (
        <div className="card" id="proj-scan">
          <div className="card-kicker">Scan das 6 camadas <small>nota {r.scan.overall}</small></div>
          <div className="layer-mini">{r.scan.layers?.map((l) => <span key={l.layer}><b>{l.layer}</b> {l.name}<i>{l.score ?? '—'}</i></span>)}</div>
          {onAbrirDominio && schemas.length > 0 && <button className="link-btn" onClick={onAbrirDominio}>Abrir o diagnóstico completo deste domínio</button>}
        </div>
      )}
      {r.consumo && (
        <div className="card" id="proj-consumo">
          <div className="card-kicker">Workspace de consumo <small>{r.consumo.workspace} · nota {r.consumo.score ?? '—'}</small></div>
          <div className="cons-mini">{r.consumo.checks?.map((c) => (
            <div key={c.id} className={`cm st-${c.status}`}><b>{c.id}</b> {c.title}<small>{c.summary}</small></div>))}</div>
        </div>
      )}
      {r.agentes && r.agentes.length > 0 && (
        <div className="card" id="proj-agentes">
          <div className="card-kicker">{modo === 'lancamento' ? 'Salas novas' : 'Salas visíveis'} <small>da menos pronta para a mais pronta</small></div>
          <div className="ev"><table><thead><tr><th>Genie Agent</th><th>Prontidão</th><th>O que falta</th><th>Benchmarks</th></tr></thead>
            <tbody>{r.agentes.slice(0, 40).map((a) => (
              <tr key={a.space_id} className={a.nota >= 80 ? 'hl' : ''}>
                <td className="ag-title"><a href={sala(a.space_id)} target="_blank" rel="noreferrer"><b>{a.title}</b> <ExternalLink size={11} /></a>{a.create_time && <small> criada em {quando(a.create_time)}</small>}</td>
                <td className={a.nota < 50 ? 't-falha' : a.nota < 80 ? '' : 't-ok'}>{a.nota}</td>
                <td>{a.itens.filter((i) => !i.ok).map((i) => <span key={i.id} className="falta" title={i.how}>{i.label}</span>)}
                  {a.itens.every((i) => i.ok) && <span className="t-ok">nada</span>}</td>
                <td>{a.n_benchmarks}</td>
              </tr>))}</tbody></table></div>
        </div>
      )}
      {r.desvios && r.desvios.length > 0 && (
        <div className="card" id="proj-desvios">
          <div className="card-kicker">{r.mode === 'ambiente' ? <>Quem respondeu cada pergunta da amostra <small>a sala de origem ou outra, no Genie One</small></>
            : <>Quem respondeu pelas salas novas <small>as perguntas de cada sala nova, no Genie One</small></>}</div>
          <div className="desvios">{r.desvios.map((d) => (
            <div key={d.sala} className={`desvio ${d.pela_sala === d.perguntas ? 'v-ok' : 'v-falha'}`}>
              <b>{d.sala}</b>
              <span className="desvio-n"><i>{d.pela_sala}</i> de {d.perguntas} pela própria sala</span>
              {d.outras.length > 0 && <small>As outras foram para: {d.outras.map(([n, c]) => `${n} (${c})`).join(', ')}</small>}
            </div>))}</div>
          {r.desvios.some((d) => d.pela_sala < d.perguntas) && <div className="how">Quando a sala antiga ganha, o Genie One não está errado: ele escolhe pela descrição e pela certificação.
            Certifique a nova, deixe claro na descrição de cada uma o que ela responde, e depreque ou tire o compartilhamento da antiga.</div>}
        </div>
      )}
      {r.grupos && r.grupos.length > 0 && (
        <div className="card" id="proj-grupos">
          <div className="card-kicker">Assuntos com mais de uma sala <small>salas que leem quase as mesmas tabelas; cada grupo precisa de uma oficial</small></div>
          <div className="grupos">{r.grupos.slice(0, 12).map((g, i) => (
            <div key={i} className="grupo">
              <div className="grupo-top"><b>{g.salas.length} salas</b><small>{g.tabelas_comuns.slice(0, 3).map((t) => t.split('.').pop()).join(', ')}</small></div>
              <ul>{g.salas.slice(0, 6).map((s, j) => <li key={s.space_id}>{j === 0 && <span className="pill st-ok">mais pronta</span>} <a href={sala(s.space_id)} target="_blank" rel="noreferrer">{s.title}</a> <i>{s.nota}</i></li>)}
                {g.salas.length > 6 && <li className="muted">e mais {g.salas.length - 6}</li>}</ul>
            </div>))}</div>
          <div className="how">Escolha a oficial de cada grupo (em geral, a mais pronta), certifique, e depreque ou tire o compartilhamento das outras.</div>
        </div>
      )}
      {r.copias && r.copias.length > 0 && (
        <div className="card" id="proj-copias">
          <div className="card-kicker">A mesma sala em vários ambientes <small>dev, homologação e produção visíveis ao mesmo tempo</small></div>
          <div className="grupos">{r.copias.slice(0, 12).map((c, i) => (
            <div key={i} className="grupo">
              <div className="grupo-top"><b>{c.salas.length} cópias</b><small>{c.ambientes.join(' · ')}</small></div>
              <ul>{c.salas.map((s) => <li key={s.space_id}><span className={`pill ${s.ambiente === 'prd' ? 'st-ok' : 'st-parcial'}`}>{s.ambiente}</span> <a href={sala(s.space_id)} target="_blank" rel="noreferrer">{s.title}</a> <i>{s.nota}</i></li>)}</ul>
            </div>))}</div>
          <div className="how">Para o negócio, só a de produção deveria estar visível: tire o compartilhamento das cópias de dev e homologação
            (ou restrinja ao time de dados). Senão, o Genie One pode responder com dados de teste.</div>
        </div>
      )}
      {r.concorrentes && r.concorrentes.length > 0 && (
        <div className="card" id="proj-concorrentes">
          <div className="card-kicker">Salas que competem <small>leem quase as mesmas tabelas: o Genie One pode escolher a errada</small></div>
          <div className="ev"><table><thead><tr><th>Sala</th><th>Concorre com</th><th>Tabelas em comum</th></tr></thead>
            <tbody>{r.concorrentes.map((c, i) => (
              <tr key={i}><td><b>{c.a}</b></td><td>{c.b}</td><td>{c.sobreposicao}% <small>{c.comuns.slice(0, 3).map((t) => t.split('.').pop()).join(', ')}</small></td></tr>))}</tbody></table></div>
          <div className="how">Certifique a oficial, depreque ou tire o compartilhamento da outra, ou diga na descrição de cada uma quando usar.</div>
        </div>
      )}
      {r.perguntas && r.perguntas.length > 0 && (
        <div className="card" id="proj-perguntas-res">
          <div className="card-kicker">No Genie One <small>pelo MCP, o caminho do Claude</small></div>
          <div className="proj-qs">{r.perguntas.map((p, i) => {
            const ok = p.value_verdict === 'igual'
            return (
              <div key={i} className={`pq ${p.roteou === false || (p.value_verdict && !ok) ? 'v-falha' : ok ? 'v-ok' : ''}`}>
                <div className="pq-top">
                  <b>{p.question}</b>
                  <div className="pq-pills">
                    {p.roteou !== null && p.roteou !== undefined && (p.roteou
                      ? <span className="pill st-ok"><CheckCircle2 size={11} /> respondeu pela sala</span>
                      : <span className="pill st-falha"><XCircle size={11} /> respondeu por outra sala</span>)}
                    {p.value_verdict && (ok ? (p.roteou === false ? <span className="pill st-parcial">número certo, de outra sala</span> : <span className="pill st-ok">número certo</span>)
                      : <span className="pill st-falha">{p.value_verdict === 'sem_sql' ? 'sem número' : 'número diferente do oficial'}</span>)}
                  </div>
                </div>
                <small className="muted">{p.agente ? <>deveria responder: <b>{p.agente}</b> · </> : null}
                  respondeu: <b>{p.agentes_usados.length ? p.agentes_usados.join(', ') : 'direto nas tabelas, sem Genie Agent'}</b>{p.origem ? ` · pergunta do ${p.origem === 'benchmark da sala' ? 'benchmark da sala' : p.origem}` : ''}</small>
                <button className="link-btn" onClick={() => setAberta(aberta === i ? null : i)}>{aberta === i ? 'Esconder' : 'Ver'} a resposta</button>
                {aberta === i && <><div className="muted small">{p.detail}</div><GenieText text={p.genie_text ?? ''} />
                  {p.genie_sql && <pre className="code light pq-sql">{p.genie_sql}</pre>}
                  {p.deep_link && <a className="link-btn" href={p.deep_link} target="_blank" rel="noreferrer">abrir no Genie One</a>}</>}
              </div>
            )
          })}</div>
        </div>
      )}
    </div>
  )
}

function Detalhe({ id, cfg, ws, setWs, onVoltar, onAbrirDominio }: {
  id: string; cfg: Config; ws: Workspace; setWs: (w: Workspace) => void; onVoltar: () => void
  onAbrirDominio: (schemas: string[], spaces: string[]) => void
}) {
  const [p, setP] = useState<Projeto | null>(null)
  const [ex, setEx] = useState<Execucao | null>(null)
  const [rodando, setRodando] = useState(false)
  const [prog, setProg] = useState('')
  const [err, setErr] = useState('')
  const carregar = async (abrirUltima = true) => {
    const pj = await api<Projeto>(`/api/projetos/${id}`)
    if (pj.config.workspace_host && !ws.host) setWs({ host: pj.config.workspace_host, token: '' })
    setP(pj)
    const ult = pj.historico[pj.historico.length - 1]
    if (abrirUltima && ult) setEx(await api<Execucao>(`/api/projetos/${id}/execucoes/${ult.id}`))
  }
  useEffect(() => { carregar().catch((e) => setErr(e.message)) }, [id])
  const executar = async () => {
    setErr(''); setRodando(true); setProg('')
    try {
      const r = await job<Execucao>(`/api/projetos/${id}/executar`, { workspace: ws }, setProg)
      setEx(r); await carregar(false)
    } catch (e: any) { setErr(e.message) } finally { setRodando(false) }
  }
  const abrir = async (rid: string) => { setEx(await api<Execucao>(`/api/projetos/${id}/execucoes/${rid}`)) }
  const excluir = async () => { if (confirm('Excluir o projeto e as execuções?')) { await api(`/api/projetos/${id}`, undefined, 'DELETE'); onVoltar() } }
  if (!p) return <div className="card">{err ? <div className="err">{err}</div> : <Loader2 className="spin" />}</div>
  const Icon = ICON[p.mode]
  const atual = p.historico.findIndex((h) => h.id === ex?.id)
  const anterior = atual > 0 ? p.historico[atual - 1] : undefined
  const delta: Record<string, number> = ex?.delta ?? {}
  if (ex && anterior && !ex.delta) Object.assign(delta, diff(ex.summary, anterior))
  const c = p.config
  return (
    <div className="proj-det" id="proj-det">
      <button className="link-btn" id="proj-voltar" onClick={onVoltar}><ArrowLeft size={14} /> Projetos</button>
      <div className="card proj-head">
        <div className="proj-title"><span className={`modo-badge m-${p.mode}`}><Icon size={14} /> {p.modo_label}</span>
          <h2>{p.name}</h2>{p.description && <p className="muted">{p.description}</p>}
          <small className="muted">{p.visibility === 'shared' ? <><Users size={12} /> compartilhado</> : <><Lock size={12} /> só você</>}
            {' · '}{p.mine ? 'seu' : `de ${p.owner}`} · {p.execucoes} execução(ões)</small>
        </div>
        <div className="proj-escopo">
          {p.mode === 'dominio' && <span><b>Schemas</b> {c.schemas.join(', ')}</span>}
          {p.mode === 'lancamento' && <span><b>Salas</b> {c.spaces.length ? `${c.spaces.length} informada(s)` : ''}{c.desde_dias ? `${c.spaces.length ? ' + ' : ''}criadas nos últimos ${c.desde_dias} dias` : ''}</span>}
          {p.mode === 'ambiente' && <span><b>Workspace</b> {c.workspace_host || 'o do app'} · amostra de {c.amostra} sala(s)</span>}
          <span><b>Perguntas</b> {c.perguntas.length ? `${c.perguntas.length} do projeto` : p.mode === 'dominio' ? 'nenhuma' : 'as de benchmark das salas'}</span>
        </div>
        {p.mine && <div className="proj-acoes">
          <button className="btn btn-glass sm" id="proj-vis" onClick={async () => { await api(`/api/projetos/${id}`, { visibility: p.visibility === 'shared' ? 'private' : 'shared' }, 'PATCH'); carregar(false) }}>
            {p.visibility === 'shared' ? <><Lock size={13} /> Deixar só para mim</> : <><Users size={13} /> Compartilhar com o time</>}</button>
          <button className="icon-btn" title="Excluir o projeto" onClick={excluir}><Trash2 size={15} /></button></div>}
      </div>
      <div className="card" id="proj-executar">
        {!p.mine ? <div className="how">Projeto de <b>{p.owner}</b>: você vê as execuções, mas só quem criou executa (a avaliação pergunta com o login de quem executa).
          Para medir com o seu acesso, crie um projeto seu com o mesmo escopo.</div> : <>
        {c.workspace_host && <div className="how">Este projeto avalia <b>{c.workspace_host.replace(/^https?:\/\//, '')}</b>. Informe o token da persona de teste desse workspace abaixo (ele não é salvo).</div>}
        <WorkspaceBox ws={ws} setWs={setWs} cfg={cfg} compact />
        <div className="val-run">
          <button className="btn btn-lava" id="proj-run" onClick={executar} disabled={rodando}>
            {rodando ? <Loader2 size={16} className="spin" /> : <Play size={16} />} Executar a avaliação</button>
          {rodando && <span className="muted">{prog || 'Começando…'}</span>}
        </div></>}
        {err && <div className="err">{err}</div>}
      </div>
      {p.historico.length > 0 && (
        <div className="card" id="proj-hist">
          <div className="card-kicker">Execuções <small>clique para abrir · a seta compara com a execução anterior (verde melhorou, vermelho piorou); acerto e roteamento só se comparam com as mesmas perguntas</small></div>
          <div className="ev"><table><thead><tr><th>Quando</th>{METRICAS.filter((m) => m.modos.includes(p.mode)).map((m) => <th key={m.label}>{m.label}</th>)}<th>Tempo</th></tr></thead>
            <tbody>{[...p.historico].reverse().map((h, i, arr) => {
              const prev = arr[i + 1]
              return (
                <tr key={h.id} className={h.id === ex?.id ? 'hl sel' : ''} onClick={() => abrir(h.id)} style={{ cursor: 'pointer' }}>
                  <td>{quando(h.created_at)}</td>
                  {METRICAS.filter((m) => m.modos.includes(p.mode)).map((m) => (
                    <td key={m.label}>{fmt(h[m.k] as number | null, m.sufixo)}
                      {prev && <Delta v={diff(h, prev)[m.k as string]} menor={m.menor} />}</td>))}
                  <td>{h.elapsed_s ? `${Math.round(h.elapsed_s)} s` : '—'}</td>
                </tr>)
            })}</tbody></table></div>
        </div>
      )}
      {ex && (
        <>
          <div className="card"><div className="card-kicker">Execução de {quando(ex.created_at)} {anterior && <small>comparada com {quando(anterior.created_at)}</small>}</div>
            <Kpis modo={p.mode} s={ex.summary} delta={delta} historico={p.historico} /></div>
          <Resultado ex={ex} modo={p.mode} schemas={c.schemas} host={cfg.host || ''} onAbrirDominio={() => onAbrirDominio(c.schemas, c.spaces)} />
        </>
      )}
    </div>
  )
}

export default function Projetos({ cfg, ws, setWs, onAbrirDominio }: {
  cfg: Config; ws: Workspace; setWs: (w: Workspace) => void; onAbrirDominio: (schemas: string[], spaces: string[]) => void
}) {
  const [items, setItems] = useState<ProjetoItem[] | null>(null)
  const [onde, setOnde] = useState('')
  const [novo, setNovo] = useState(false)
  const [sel, setSel] = useState<string | null>(null)
  const [err, setErr] = useState('')
  const carregar = () => api<{ items: ProjetoItem[]; onde: string }>('/api/projetos').then((r) => { setItems(r.items); setOnde(r.onde) }).catch((e) => setErr(e.message))
  useEffect(() => { carregar() }, [])
  if (sel) return <Detalhe id={sel} cfg={cfg} ws={ws} setWs={setWs} onAbrirDominio={onAbrirDominio} onVoltar={() => { setSel(null); carregar() }} />
  return (
    <div className="projetos" id="projetos">
      <div className="proj-intro">
        <div>
          <h2><Boxes size={22} /> Projetos de avaliação</h2>
          <p className="muted">Um escopo, um modo e as perguntas que você quer medir de novo a cada mudança. Cada execução fica salva
            ({onde || '…'}), com a diferença em relação à anterior.</p>
        </div>
        {!novo && <button className="btn btn-lava" id="proj-novo-btn" onClick={() => setNovo(true)}><FolderPlus size={16} /> Novo projeto</button>}
      </div>
      {novo && <Novo onCancelar={() => setNovo(false)} onCriado={(p) => { setNovo(false); carregar(); setSel(p.id) }} />}
      {err && <div className="err">{err}</div>}
      {!novo && items && !items.length && (
        <div className="modos-proj vazio">{MODOS.map(({ id, label, Icon, pergunta, texto }) => (
          <button key={id} className="modo-proj" onClick={() => setNovo(true)}><Icon size={20} /><b>{label}</b><i>{pergunta}</i><small>{texto}</small></button>))}</div>
      )}
      <div className="proj-list" id="proj-list">
        {items?.map((p) => {
          const Icon = ICON[p.mode]
          const u = p.ultima, a = p.anterior
          return (
            <button key={p.id} className="card proj-card" data-proj={p.id} onClick={() => setSel(p.id)}>
              <span className={`modo-badge m-${p.mode}`}><Icon size={13} /> {p.modo_label}</span>
              <b>{p.name}</b>
              {p.description && <small className="muted">{p.description}</small>}
              <div className="proj-card-kpis">
                {u ? METRICAS.filter((m) => m.modos.includes(p.mode)).slice(0, 3).map((m) => (
                  <span key={m.label}><small>{m.label}</small><b>{fmt(u[m.k] as number | null, m.sufixo)}</b>
                    {a && <Delta v={diff(u, a)[m.k as string]} menor={m.menor} />}</span>))
                  : <small className="muted">ainda não executado</small>}
              </div>
              <small className="muted">{p.execucoes} execução(ões){u ? ` · última em ${quando(u.created_at)}` : ''} · {p.visibility === 'shared' ? 'compartilhado' : 'só você'}{p.mine ? '' : ` · de ${p.owner}`}</small>
            </button>
          )
        })}
      </div>
    </div>
  )
}
