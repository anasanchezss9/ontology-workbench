import { Brain, CheckCircle2, Copy, Database, Download, FileText, GitFork, Loader2, MessageSquare, Search, Sparkles, TriangleAlert, Wand2, XCircle } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Config, Scan, Workspace, api, job, wsLabel } from '../api'
import { WorkspaceBox } from './Consumo'
import { GenieText } from './Validator'

// Ideia e leitura do stream adaptadas do "Laboratório Genie One multissalas" (Lucas Thomaz, Field Toolbox).

interface Textos {
  skill: string; recomendacoes: string; skill_md: string; instrucoes: string
  chars: Record<string, number>; skill_path: string; skill_path_ws: string; avisos: string[]
}
interface Call { id: string; name: string; tipo: string; agente?: string; detalhe?: string; status?: string; saida?: string; t?: number }
interface Rodada {
  rep: number; modo: string; status: string; texto?: string; principal?: string | null; esclarecimento?: boolean; certa?: boolean | null
  secs?: number; erro?: string; calls?: Call[]; comentarios?: string[]
  resumo?: { agentes: string[]; sql_proprio: number; memoria: number; skill: boolean }
}
interface Comp {
  modo: string; label: string; rodadas: number; certas: number; avaliadas: number; agentes_media: number
  com_sql_proprio: number; com_memoria: number; com_skill?: number; tempo_medio: number; valores: string[]; estavel: boolean
}
interface Res {
  pergunta: string; canal: string; esperado: string; esperado_num: number | null; workspace: string
  rodadas: Rodada[]; comparativo: Comp[]; skill: string; aviso_memoria: boolean
}

const MODOS: [string, string, string][] = [
  ['livre', 'Só a pergunta', 'o que o diretor digita'],
  ['recomendado', 'Regras no texto', 'o que o projeto do Claude mandaria junto'],
  ['skill', 'Com a Skill', 'chama /<skill> antes da pergunta'],
]
const TIPO: Record<string, { label: string; Icon: any; cls: string }> = {
  agente: { label: 'Genie Agent', Icon: Sparkles, cls: 'ok' },
  sql: { label: 'SQL próprio', Icon: Database, cls: 'falha' },
  sql_resposta: { label: 'Consulta', Icon: Database, cls: 'parcial' },
  memoria: { label: 'Memória', Icon: Brain, cls: 'parcial' },
  busca: { label: 'Busca', Icon: Search, cls: '' },
  skill: { label: 'Skill', Icon: FileText, cls: 'ok' },
  outra: { label: 'Outra', Icon: MessageSquare, cls: '' },
}

function regrasPadrao(scan: Scan) {
  const cur = scan.scope.filter((s) => s.kind === 'curado').map((s) => s.schema)
  const bru = scan.scope.filter((s) => s.kind === 'bruto').map((s) => s.schema)
  return ['## Regras do negócio',
    '- Período: "neste ano" e "em <ano>" seguem o calendário fiscal da empresa; se a pergunta não disser, pergunte.',
    '- Quando o mesmo termo tiver definições diferentes por área (ex.: receita em Vendas e em Finanças), pergunte a área.',
    '- Valores em R$, com a regra de status da medida oficial (ex.: receita só com vendas faturadas).',
    '', '## Limites',
    cur.length ? `- Dados oficiais: ${cur.join(', ')} (camada curada).` : '- Dados oficiais: a camada curada do domínio.',
    bru.length ? `- Não use a camada bruta (${bru.join(', ')}) nem SQL próprio sobre ela.` : '- Não use a camada bruta nem SQL próprio sobre ela.',
    '- Se nenhum Genie Agent oficial tiver o dado, diga qual dado faltou. Não estime.'].join('\n')
}

function baixar(nome: string, conteudo: string) {
  const a = document.createElement('a')
  a.href = URL.createObjectURL(new Blob([conteudo], { type: 'text/markdown' }))
  a.download = nome; a.click(); URL.revokeObjectURL(a.href)
}

function TextoCard({ id, title, sub, body, file, chars, extra }: { id: string; title: string; sub: string; body: string; file: string; chars: number; extra?: React.ReactNode }) {
  const [copied, setCopied] = useState(false)
  return (
    <div className="card txt-card" id={id}>
      <div className="txt-head">
        <div><b>{title}</b><small>{sub}</small></div>
        <span className="muted">{chars.toLocaleString('pt-BR')} caracteres</span>
        <button className="btn btn-ghost" onClick={async () => { await navigator.clipboard?.writeText(body); setCopied(true); setTimeout(() => setCopied(false), 1500) }}>
          <Copy size={14} /> {copied ? 'Copiado' : 'Copiar'}</button>
        <button className="btn btn-ghost" onClick={() => baixar(file, body)}><Download size={14} /> Baixar</button>
      </div>
      <pre className="code light txt-body">{body}</pre>
      {extra}
    </div>
  )
}

function Passos({ r }: { r: Rodada }) {
  const calls = (r.calls ?? []).filter((c) => c.tipo !== 'outra')
  if (!calls.length) return <div className="muted small">Sem chamadas registradas neste canal.</div>
  return (
    <ol className="passos">
      {calls.map((c, i) => {
        const t = TIPO[c.tipo] ?? TIPO.outra
        return (
          <li key={i} className={`passo p-${t.cls}`}>
            <span className={`pill st-${t.cls || 'sem_acesso'}`}><t.Icon size={11} /> {t.label}</span>
            <code className="passo-nome">{c.name}</code>
            {c.agente && <b>{c.agente}</b>}
            {c.detalhe && <span className="passo-det">{c.detalhe}</span>}
          </li>
        )
      })}
    </ol>
  )
}

export default function Caminhos({ scan, cfg, ws, setWs }: { scan: Scan; cfg: Config; ws: Workspace; setWs: (w: Workspace) => void }) {
  const spaces = scan.spaces ?? []
  const [sel, setSel] = useState<string[]>(() => spaces.filter((s) => /curad|certif|oficial/i.test(s.title)).map((s) => s.space_id).slice(0, 3))
  const [notas, setNotas] = useState<Record<string, string>>({})
  const [assunto, setAssunto] = useState('vendas do domínio piloto')
  const [skill, setSkill] = useState('vendas-oficial')
  const [regras, setRegras] = useState(() => regrasPadrao(scan))
  const [textos, setTextos] = useState<Textos | null>(null)
  const [gerando, setGerando] = useState(false)
  const [pergunta, setPergunta] = useState('')
  const [sql, setSql] = useState('')
  const [modos, setModos] = useState<string[]>(['livre', 'recomendado'])
  const [reps, setReps] = useState(1)
  const [canal, setCanal] = useState<'chat' | 'mcp'>('mcp')
  const [running, setRunning] = useState(false)
  const [partial, setPartial] = useState<Rodada[]>([])
  const [prog, setProg] = useState('')
  const [res, setRes] = useState<Res | null>(null)
  const [err, setErr] = useState('')
  const [aberta, setAberta] = useState<number | null>(null)

  const agentes = useMemo(() => spaces.filter((s) => sel.includes(s.space_id))
    .map((s) => ({ space_id: s.space_id, title: s.title, nota: notas[s.space_id] ?? '' })), [spaces, sel, notas])
  const body = { agentes, regras, assunto, skill }

  async function gerar() {
    setGerando(true); setErr('')
    try { setTextos(await api<Textos>('/api/caminhos/textos', body)) } catch (e: any) { setErr(e.message) } finally { setGerando(false) }
  }
  async function rodar() {
    if (pergunta.trim().length < 3) return setErr('Escreva a pergunta.')
    if (!agentes.length) return setErr('Escolha ao menos um Genie Agent oficial em "Textos".')
    setRunning(true); setErr(''); setRes(null); setPartial([]); setProg('')
    try {
      setRes(await job<Res>('/api/caminhos', {
        pergunta, esperado_sql: sql, modos, repeticoes: reps, canal, textos: body, workspace: ws,
        scope: scan.scope, scope_spaces: spaces.map((s) => s.space_id),
      }, setProg, setPartial))
    } catch (e: any) { setErr(e.message) } finally { setRunning(false) }
  }
  const rodadas = res?.rodadas ?? partial
  // Pergunta de exemplo a partir do schema curado da demo que estiver no scan (instalar.py --demo).
  const ouro = scan.scope.map((s) => s.schema).find((s) => s.endsWith('_ouro'))
  const exemplo = () => {
    if (!ouro) return
    if (ouro.endsWith('bela_raiz_ouro')) {
      setPergunta('Qual foi a receita líquida faturada da Bela Raiz em 2026?')
      setSql(`SELECT round(sum(valor_liquido),2) FROM ${ouro}.fato_vendas WHERE year(data)=2026 AND status='FATURADO'`)
    } else {
      setPergunta('Qual foi a receita líquida faturada da Bela Raiz no ciclo C10/2026?')
      setSql(`SELECT round(SUM(valor_liquido), 2) FROM ${ouro}.fato_pedidos WHERE ciclo = 'C10/2026' AND status = 'FATURADO'`)
    }
  }

  return (
    <div className="caminhos">
      <div className="val-intro">
        <GitFork size={26} />
        <div>
          <h3>O que muda a resposta do Genie One?</h3>
          <p>A mesma pergunta em três caminhos: <b>só a pergunta</b> (o que o diretor digita), <b>com as regras no texto</b> (o
            que o projeto do Claude mandaria junto) e <b>com uma Skill</b>. Para cada rodada, o passo a passo real: quais Genie
            Agents ele chamou, se escreveu SQL próprio, se leu memória de conversas antigas, o tempo e se o número bate com o
            oficial. E os textos que fazem isso funcionar: o rascunho das <b>instruções do workspace</b>, as recomendações e a Skill.</p>
        </div>
      </div>

      <div className="card cam-sec" id="cam-textos">
        <div className="card-kicker">1 · Textos <small>gerados a partir dos Genie Agents oficiais e das regras do negócio; nada é gravado no workspace</small></div>
        <div className="cam-grid">
          <div>
            <label>Genie Agents oficiais <small>{sel.length} de {spaces.length}</small></label>
            <div className="ag-list" id="cam-agentes">
              {spaces.map((s) => (
                <div key={s.space_id} className={`ag-item ${sel.includes(s.space_id) ? 'on' : ''}`}>
                  <label><input type="checkbox" checked={sel.includes(s.space_id)}
                    onChange={(e) => setSel(e.target.checked ? [...sel, s.space_id] : sel.filter((x) => x !== s.space_id))} /> {s.title}</label>
                  {sel.includes(s.space_id) && <input className="ag-nota" placeholder="O que ele responde (opcional)" value={notas[s.space_id] ?? ''}
                    onChange={(e) => setNotas({ ...notas, [s.space_id]: e.target.value })} />}
                </div>
              ))}
              {!spaces.length && <div className="muted">O scan não achou Genie Agents no escopo.</div>}
            </div>
            <div className="cam-row">
              <label>Assunto<input id="cam-assunto" value={assunto} onChange={(e) => setAssunto(e.target.value)} /></label>
              <label>Nome da Skill<input id="cam-skill" value={skill} onChange={(e) => setSkill(e.target.value)} /></label>
            </div>
          </div>
          <div>
            <label>Regras do negócio <small>período, área, medida oficial e limites; vão nos três textos</small></label>
            <textarea id="cam-regras" rows={12} className="code light" value={regras} onChange={(e) => setRegras(e.target.value)} />
          </div>
        </div>
        <div className="val-run">
          <button className="btn btn-lava" id="cam-gerar" onClick={gerar} disabled={gerando || !sel.length}>
            {gerando ? <Loader2 size={16} className="spin" /> : <Wand2 size={16} />} Gerar os textos</button>
        </div>
        {textos && (
          <div className="txt-out" id="cam-textos-out">
            {textos.avisos.map((a, i) => <div key={i} className="how impact"><TriangleAlert size={13} /> {a}</div>)}
            <TextoCard id="txt-instrucoes" title="Instruções do workspace" sub="/Workspace/.genie_workspace_instructions.md · vale para o Genie One de todo o workspace"
              body={textos.instrucoes} file="genie_workspace_instructions.md" chars={textos.chars.instrucoes}
              extra={<div className="how"><b>Como publicar:</b> o admin grava o arquivo em <code>/Workspace/.genie_workspace_instructions.md</code> (até
                20.000 caracteres) e compartilha com <b>All account users (Can View)</b>. Quem não consegue ler o arquivo fica sem as instruções, sem erro.
                Pela esteira de deploy, é um arquivo versionado como os outros.</div>} />
            <TextoCard id="txt-recomendacoes" title="Recomendações" sub="o texto que vai junto da pergunta: instruções do projeto do Claude ou prefixo"
              body={textos.recomendacoes} file="recomendacoes.md" chars={textos.chars.recomendacoes}
              extra={<div className="how"><b>Como usar:</b> nas instruções do projeto do Claude que usa o MCP do Genie One, peça para mandar estas
                regras junto com cada pergunta ao <code>genie_ask</code>. É o caminho "Regras no texto" do comparador abaixo.</div>} />
            <TextoCard id="txt-skill" title={`Skill /${textos.skill}`} sub="Skill do assistente: o Genie One carrega quando a pergunta combina com a descrição"
              body={textos.skill_md} file="SKILL.md" chars={textos.chars.skill_md}
              extra={<div className="how"><b>Como instalar:</b> para todos, em <code>{textos.skill_path_ws}</code> com Can View para os usuários; para
                testar só você, em <code>{textos.skill_path}</code>:
                <pre className="code light">{`databricks workspace mkdirs "/Workspace/Users/<você>/.assistant/skills/${textos.skill}"\ndatabricks workspace import "/Workspace/Users/<você>/.assistant/skills/${textos.skill}/SKILL.md" --file SKILL.md --format AUTO --overwrite`}</pre>
                Sem permissão de leitura, a Skill não carrega e nenhum erro aparece.</div>} />
          </div>
        )}
      </div>

      <div className="card cam-sec" id="cam-comparar">
        <div className="card-kicker">2 · Comparar os caminhos <small>mesma pergunta, cada caminho numa conversa nova</small></div>
        <WorkspaceBox ws={ws} setWs={setWs} cfg={cfg} compact />
        <div className="cam-grid">
          <div>
            <label>Pergunta<textarea id="cam-pergunta" rows={2} value={pergunta} placeholder="Qual foi a receita do último ciclo?" onChange={(e) => setPergunta(e.target.value)} /></label>
            <label>SQL do número oficial <small>opcional; com um valor único, o app diz se a resposta bate (até 1%)</small>
              <textarea id="cam-sql" rows={3} className="code light" value={sql} placeholder="SELECT …" onChange={(e) => setSql(e.target.value)} /></label>
            {!pergunta && ouro && <button className="link-btn" onClick={exemplo}>Usar a pergunta de exemplo da Bela Raiz</button>}
          </div>
          <div>
            <label>Caminhos</label>
            <div className="modos" id="cam-modos">
              {MODOS.map(([id, lab, sub]) => (
                <label key={id} className={`modo ${modos.includes(id) ? 'on' : ''}`}>
                  <input type="checkbox" checked={modos.includes(id)} onChange={(e) => setModos(e.target.checked ? [...modos, id] : modos.filter((m) => m !== id))} />
                  <b>{lab}</b><small>{id === 'skill' ? `chama /${skill} antes da pergunta (a Skill precisa estar instalada)` : sub}</small>
                </label>
              ))}
            </div>
            <div className="cam-row">
              <label>Repetições <small>o Genie One varia de uma vez para outra</small>
                <select id="cam-reps" value={reps} onChange={(e) => setReps(Number(e.target.value))}>{[1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n}</option>)}</select></label>
              <label>Canal
                <div className="seg" id="cam-canal">
                  <button className={canal === 'chat' ? 'on' : ''} onClick={() => setCanal('chat')} title="Serviço de chat da CLI: mostra cada chamada (não documentado)">Passo a passo</button>
                  <button className={canal === 'mcp' ? 'on' : ''} onClick={() => setCanal('mcp')} title="O MCP do Claude: só a resposta final e as consultas">MCP do Claude</button>
                </div></label>
            </div>
          </div>
        </div>
        <div className="val-run">
          <button className="btn btn-lava" id="cam-rodar" onClick={rodar} disabled={running || !modos.length}>
            {running ? <Loader2 size={16} className="spin" /> : <GitFork size={16} />} Comparar {modos.length} caminho(s){reps > 1 ? ` × ${reps}` : ''} em {wsLabel(ws)}</button>
          {running && <span className="muted">{prog || 'Cada rodada leva de 30 a 90 s, 3 em paralelo…'}</span>}
        </div>
        <div className="hint">"Passo a passo" usa o serviço de chat da CLI do Databricks, que não é documentado e pode mudar: serve para diagnóstico.
          A medida oficial é o "MCP do Claude", que só traz a resposta final.</div>
      </div>

      {err && <div className="err">{err}</div>}

      {res && res.comparativo.length > 0 && (
        <div className="card" id="cam-resumo">
          <div className="card-kicker">Resultado por caminho <small>{res.workspace}{res.esperado ? ` · oficial: ${res.esperado}` : ''}</small></div>
          {res.aviso_memoria && <div className="how impact" id="cam-aviso-memoria"><Brain size={13} /> <b>O Genie One leu memória ou conversas anteriores</b> de quem
            perguntou. Uma memória antiga pode trocar a regra oficial sem aviso: para medir, use uma persona sem histórico (o token de um usuário de teste).</div>}
          <div className="ev canais">
            <table>
              <thead><tr><th>Caminho</th><th>Certas</th><th>Genie Agents por rodada</th><th>Com SQL próprio</th><th>Leu memória</th><th>Carregou a Skill</th><th>Tempo médio</th><th>Valor em destaque</th></tr></thead>
              <tbody>
                {res.comparativo.map((c) => (
                  <tr key={c.modo} className={c.avaliadas && c.certas === c.avaliadas ? 'hl' : ''}>
                    <td><b>{c.label}</b></td>
                    <td className={c.avaliadas && c.certas < c.avaliadas ? 't-falha' : ''}>{c.avaliadas ? `${c.certas}/${c.avaliadas}` : '—'}</td>
                    <td>{res.canal === 'chat' ? c.agentes_media : '—'}</td>
                    <td className={c.com_sql_proprio ? 't-falha' : ''}>{res.canal === 'chat' ? `${c.com_sql_proprio}/${c.rodadas}` : '—'}</td>
                    <td>{res.canal === 'chat' ? `${c.com_memoria}/${c.rodadas}` : '—'}</td>
                    <td>{res.canal === 'chat' ? `${c.com_skill ?? 0}/${c.rodadas}` : '—'}</td>
                    <td>{c.tempo_medio} s</td>
                    <td>{c.valores.join(' · ') || '—'}{c.rodadas > 1 && <small className={c.estavel ? 't-ok' : 't-falha'}> {c.estavel ? 'estável' : 'variou'}</small>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {rodadas.length > 0 && (
        <div className="cam-rodadas" id="cam-rodadas">
          {rodadas.map((r, i) => {
            const ok = r.certa === true, bad = r.certa === false
            return (
              <div key={i} className={`card rodada ${ok ? 'v-ok' : bad ? 'v-falha' : ''}`}>
                <div className="rodada-top">
                  <b>{MODOS.find((m) => m[0] === r.modo)?.[1]}</b>{(rodadas.filter((x) => x.modo === r.modo).length > 1) && <small> · rodada {r.rep}</small>}
                  {r.status === 'rodando' || r.status === 'na fila' ? <span className="pill st-sem_acesso"><Loader2 size={11} className="spin" /> {r.status}</span>
                    : r.status === 'erro' ? <span className="pill st-falha"><XCircle size={11} /> erro</span>
                      : ok ? <span className="pill st-ok"><CheckCircle2 size={11} /> bate com o oficial</span>
                        : bad ? <span className="pill st-falha"><XCircle size={11} /> não bate</span>
                          : r.esclarecimento ? <span className="pill st-parcial">pediu esclarecimento</span> : <span className="pill st-sem_acesso">sem gabarito</span>}
                  {r.secs != null && r.status === 'ok' && <span className="muted">{r.secs} s</span>}
                </div>
                {r.status === 'ok' && (
                  <>
                    <div className="rodada-num">{r.esclarecimento ? 'Pediu esclarecimento em vez de responder' : r.principal ?? 'sem número em destaque'}</div>
                    {r.resumo && (
                      <div className="src-row">
                        <small>Usou</small>
                        {r.resumo.agentes.map((a) => <span key={a} className="src src-curado"><Sparkles size={11} /> {a}</span>)}
                        {!r.resumo.agentes.length && <span className="src src-bruto">nenhum Genie Agent</span>}
                        {r.resumo.sql_proprio > 0 && <span className="src src-fora"><Database size={11} /> SQL próprio ×{r.resumo.sql_proprio}</span>}
                        {r.resumo.memoria > 0 && <span className="src src-bruto"><Brain size={11} /> memória ×{r.resumo.memoria}</span>}
                        {r.resumo.skill && <span className="src src-curado"><FileText size={11} /> Skill carregada</span>}
                      </div>
                    )}
                    <button className="link-btn" onClick={() => setAberta(aberta === i ? null : i)}>{aberta === i ? 'Esconder' : 'Ver'} o passo a passo e a resposta</button>
                    {aberta === i && (<><Passos r={r} /><GenieText text={r.texto ?? ''} /></>)}
                  </>
                )}
                {r.erro && <div className="err small">{r.erro}</div>}
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
