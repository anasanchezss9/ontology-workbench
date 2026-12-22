import { Building2, KeyRound, Loader2, MonitorSmartphone, Play, ShieldAlert } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Config, Consumo as ConsumoRes, Scan, Workspace, job, scoreTone, wsLabel } from '../api'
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
