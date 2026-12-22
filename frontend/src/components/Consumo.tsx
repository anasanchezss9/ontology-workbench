import { Building2, KeyRound, Loader2, MonitorSmartphone, Play, ShieldAlert, Timer } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Config, Consumo as ConsumoRes, Latencia, Scan, Workspace, job, scoreTone, wsLabel } from '../api'
import { CheckCard } from './Diagnostics'

// Onde o negócio pergunta. O token fica só na memória desta aba do navegador: não vai para o histórico nem para o log.
export function WorkspaceBox({ ws, setWs, cfg, compact }: { ws: Workspace; setWs: (w: Workspace) => void; cfg: Config; compact?: boolean }) {
  const [open, setOpen] = useState(!!ws.host)
  const appHost = (cfg.host || '').replace(/^https?:\/\//, '')
  return (
    <div className={`ws-box ${compact ? 'compact' : ''}`} id="ws-box" data-tour="ws-consumo">
      <div className="seg">
        <button className={!open ? 'on' : ''} onClick={() => { setOpen(false); setWs({ host: '', token: '' }) }}>
          <MonitorSmartphone size={14} /> Workspace do app
        </button>
        <button className={open ? 'on' : ''} id="ws-outro" onClick={() => setOpen(true)}><Building2 size={14} /> Workspace de consumo</button>
      </div>
      {!open ? (
        <small className="muted">Pergunta em <b>{appHost || 'este workspace'}</b>, com o seu login.
          {!compact && ' Se os diretores perguntam de outro workspace (pelo Genie One ou pelo Claude), escolha "Workspace de consumo".'}</small>
      ) : (
        <div className="ws-fields">
          <label>Host<input id="ws-host" value={ws.host} placeholder="https://<workspace-de-consumo>.cloud.databricks.com"
            onChange={(e) => setWs({ ...ws, host: e.target.value })} /></label>
          <label><span><KeyRound size={12} /> Token</span><input id="ws-token" type="password" value={ws.token} autoComplete="off"
            placeholder="token de um usuário de teste com o acesso de um diretor"
            onChange={(e) => setWs({ ...ws, token: e.target.value })} /></label>
          {!compact && <small className="muted"><ShieldAlert size={12} /> Use o token de uma <b>persona de teste</b> com o mesmo acesso dos diretores:
            a resposta do Genie One depende do que quem pergunta enxerga. O token fica só nesta aba do navegador e não é salvo.
            Deixe o host em branco para testar a persona no workspace do app.</small>}
        </div>
      )}
    </div>
  )
}

export default function Consumo({ scan, cfg, ws, setWs, onResult }: { scan: Scan; cfg: Config; ws: Workspace; setWs: (w: Workspace) => void; onResult?: (r: ConsumoRes | null) => void }) {
  const [res, setRes] = useState<ConsumoRes | null>(null)
  useEffect(() => { onResult?.(res) }, [res])
  const [running, setRunning] = useState(false)
  const [err, setErr] = useState('')
  const [open, setOpen] = useState<string | null>(null)
  const cats = [...new Set(scan.scope.filter((s) => s.kind === 'curado').map((s) => s.schema.split('.')[0]))]

  async function run() {
    setRunning(true); setErr(''); setRes(null)
    try { setRes(await job<ConsumoRes>('/api/consumo', { workspace: ws, scope_catalogs: cats })) } catch (e: any) { setErr(e.message) } finally { setRunning(false) }
  }
  const tone = scoreTone(res?.score)
  return (
    <div className="consumo">
      <div className="val-intro">
        <Building2 size={26} />
        <div>
          <h3>O workspace de onde o negócio pergunta está pronto?</h3>
          <p>A camada aprendida da Unity Ontology vem do uso e dos ativos <b>de cada workspace</b>, e a configuração do Genie One
            (instruções, Genie Agents compartilhados) também. Um workspace isolado, só de consumo, começa sem nada disso. O que vale lá
            é o conhecimento modelado no Unity Catalog, desde que o workspace enxergue o catálogo curado e não a camada bruta.
            Estes 7 checks olham esse workspace com a identidade escolhida; ficam fora da nota das 6 camadas.</p>
        </div>
      </div>
      <WorkspaceBox ws={ws} setWs={setWs} cfg={cfg} />
      <div className="val-run">
        <button className="btn btn-lava" id="cons-run" onClick={run} disabled={running}>
          {running ? <Loader2 size={16} className="spin" /> : <Play size={16} />} Verificar {wsLabel(ws)}
        </button>
        {running && <span className="muted">Lendo MCP, instruções, Genie Agents, catálogos e uso (cerca de 30 segundos)…</span>}
      </div>
      {err && <div className="err">{err}</div>}
      {res && (
        <div className="val-out" id="cons-out">
          <div className="acc">
            <div className={`acc-ring t-${tone}`} style={{ ['--p' as any]: `${res.score ?? 0}%` }}><span>{res.score ?? '—'}</span></div>
            <div>
              <b>Prontidão do workspace de consumo</b>
              <div className="acc-stats">
                <span>workspace <b>{res.workspace}</b></span>
                {res.workspace_id && <span>ID <b>{res.workspace_id}</b></span>}
                <span>identidade <b>{res.identity || '—'}</b></span>
                <span>{res.elapsed_s}s</span>
              </div>
              {!res.persona && <div className="hint"><ShieldAlert size={12} /> Resultado com o <b>seu</b> acesso. Se você é admin,
                C3 (Genie Agents) e C5 (camada bruta) mostram mais do que um diretor vê: para medir o que eles enxergam, rode de novo
                com o token de uma persona de teste.</div>}
              <p>Comece pelo que falha: sem o MCP, nada chega ao Claude; sem instruções e sem Genie Agents, o Genie One vai direto
                nas tabelas; com a bronze visível, ele pode responder com ela. Depois, leve Pages e Metric Views pela esteira e
                acompanhe no Ontology Manager deste workspace (saúde e lacunas por domínio).</p>
            </div>
          </div>
          {res.latencia && <TempoResposta l={res.latencia} />}
          <div className="checks">
            {res.checks.map((c) => (
              <CheckCard key={c.id} c={{ ...c, layer: -1, fix: null, evidence_total: c.evidence.length }} open={open === c.id}
                onToggle={() => setOpen(open === c.id ? null : c.id)} onFix={() => {}} />
            ))}
          </div>
        </div>
      )}
    </div>
  )
}

const PASSO: Record<string, string> = {
  ask_genie_space: 'Chamada a um Genie Agent', execute_sql_query: 'SQL no warehouse', load_skills: 'Carregar Skills',
  create_canvas: 'Montar canvas', web_search: 'Busca na web', send_notification_email: 'Enviar e-mail',
}

/** Tempo de resposta do Genie One no workspace, pelo Genie One Tracing (C8). */
function TempoResposta({ l }: { l: Latencia }) {
  const max = Math.max(...l.lentas.map((x) => x.segundos), 1)
  return (
    <div className="card tempo" id="tempo-resposta">
      <div className="card-kicker"><Timer size={13} /> Tempo de resposta do Genie One <small>últimos 14 dias, pelo Genie One Tracing; sem as perguntas que o app fez</small></div>
      <div className="tempo-kpis">
        <div><b>{l.p50} s</b><span>metade das respostas em até</span></div>
        <div><b>{l.p95} s</b><span>95% em até</span></div>
        <div><b>{l.perguntas}</b><span>respostas medidas</span></div>
      </div>
      <div className="tempo-grade">
        <div>
          <h4>Por canal</h4>
          <table className="tempo-t"><thead><tr><th>Canal</th><th>Perguntas</th><th>p50</th><th>p95</th></tr></thead>
            <tbody>{l.canais.map((c) => <tr key={c.canal}><td>{c.canal}</td><td>{c.perguntas}</td><td>{c.p50} s</td><td>{c.p95} s</td></tr>)}</tbody></table>
        </div>
        <div>
          <h4>Por quantidade de Genie Agents chamados</h4>
          <table className="tempo-t"><thead><tr><th>Agents</th><th>Perguntas</th><th>p50</th><th>p95</th></tr></thead>
            <tbody>{l.por_agentes.map((a) => <tr key={a.agentes}><td>{a.agentes}</td><td>{a.perguntas}</td><td>{a.p50} s</td><td>{a.p95} s</td></tr>)}</tbody></table>
        </div>
        <div>
          <h4>Por passo</h4>
          <table className="tempo-t"><thead><tr><th>Passo</th><th>Chamadas</th><th>p50</th><th>p95</th></tr></thead>
            <tbody>{l.passos.map((p) => <tr key={p.passo}><td>{PASSO[p.passo] ?? p.passo}{p.erros > 0 && <small className="st-falha-t"> · {p.erros} erro(s)</small>}</td>
              <td>{p.chamadas}</td><td>{p.p50} s</td><td>{p.p95} s</td></tr>)}</tbody></table>
        </div>
      </div>
      <h4>As mais lentas <small>onde foi o tempo: Genie Agents, SQL e o resto (busca, planejamento e escrita da resposta)</small></h4>
      <div className="tempo-lentas">
        {l.lentas.map((x, i) => {
          const resto = Math.max(0, x.segundos - x.seg_agentes - x.seg_sql)
          return (
            <div key={i} className="tempo-l">
              <div className="tempo-l-top"><b>{x.segundos} s</b><small>{x.quando.replace('T', ' ')} · {x.canal} · {x.agentes} Genie Agent(s){x.erro ? ' · com erro' : ''}</small></div>
              <div className="tempo-q">{x.pergunta || '(sem o texto da pergunta)'}</div>
              <div className="tempo-barra" style={{ width: `${(100 * x.segundos) / max}%` }} title={`Genie Agents ${x.seg_agentes} s · SQL ${x.seg_sql} s · resto ${resto.toFixed(1)} s`}>
                <i className="ag" style={{ flex: x.seg_agentes }} /><i className="sql" style={{ flex: x.seg_sql }} /><i className="resto" style={{ flex: resto }} />
              </div>
            </div>
          )
        })}
      </div>
      <div className="tempo-leg"><span><i className="ag" /> Genie Agents</span><span><i className="sql" /> SQL</span><span><i className="resto" /> busca, planejamento e resposta</span></div>
    </div>
  )
}
