import { BookOpen, CheckCircle2, CircleHelp, Layers, Loader2, Search, Split, TriangleAlert, XCircle } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Config, Scan, Terms as TermsRes, Workspace, job, scoreTone, wsLabel } from '../api'
import { WorkspaceBox } from './Consumo'

const VERDICT: Record<string, { label: string; cls: string; Icon: any }> = {
  page_oficial: { label: 'Tem definição oficial', cls: 'ok', Icon: CheckCircle2 },
  page_sem_dominio: { label: 'Page sem Domain', cls: 'parcial', Icon: TriangleAlert },
  page_outro_dominio: { label: 'Page em Domain de outro assunto', cls: 'parcial', Icon: TriangleAlert },
  page_diferente: { label: 'Veio outra Page, não a esperada', cls: 'parcial', Icon: TriangleAlert },
  ambiguo: { label: 'Mesmo termo, definições diferentes', cls: 'falha', Icon: Split },
  ambiguo_aprendido: { label: 'Aprendido de várias áreas', cls: 'falha', Icon: Split },
  so_aprendido: { label: 'Só o que a Ontology aprendeu', cls: 'parcial', Icon: TriangleAlert },
  so_relacionado: { label: 'Só Pages relacionadas', cls: 'parcial', Icon: TriangleAlert },
  nada: { label: 'A Ontology não conhece', cls: 'falha', Icon: XCircle },
  erro: { label: 'Erro', cls: 'falha', Icon: XCircle },
}
const SCOPE: Record<string, string> = { curado: 'domínio avaliado', bruto: 'camada bruta', fora: 'fora do escopo avaliado', '-': '' }
const EXEMPLO = 'receita | Receita Líquida\nconsultora ativa\nciclo\nmargem\ncliente ativo'

// Uma linha por termo; depois de "|", o título da Page ou o ativo (catalogo.schema.nome) que deveria responder.
function parse(text: string) {
  return text.split('\n').map((l) => l.trim()).filter(Boolean).map((l) => {
    const [term, expected = ''] = l.split('|').map((x) => x.trim())
    return { term, expected }
  })
}

export default function Termos({ scan, cfg, ws, setWs, onResult }: { scan: Scan; cfg: Config; ws: Workspace; setWs: (w: Workspace) => void; onResult?: (r: TermsRes | null) => void }) {
  const [text, setText] = useState('')
  const [res, setRes] = useState<TermsRes | null>(null)
  useEffect(() => { onResult?.(res) }, [res])
  const [running, setRunning] = useState(false)
  const [err, setErr] = useState('')

  async function run() {
    const terms = parse(text)
    if (!terms.length) return setErr('Informe ao menos um termo.')
    setRunning(true); setErr(''); setRes(null)
    try { setRes(await job<TermsRes>('/api/terms', { terms, scope: scan.scope, workspace: ws,
      scope_domains: scan.scope_domains ?? [], domain_parents: scan.domain_parents ?? {} })) } catch (e: any) { setErr(e.message) } finally { setRunning(false) }
  }
  const n = res?.results.length ?? 0
  const amb = (res?.counts.ambiguo ?? 0) + (res?.counts.ambiguo_aprendido ?? 0)
  return (
    <div className="termos">
      <div className="val-intro">
        <Search size={26} />
        <div>
          <h3>O que a Unity Ontology sabe sobre os termos do negócio?</h3>
          <p>Para cada termo, o app usa a mesma busca que o Genie One e o Claude usam pelo MCP (<code>ontology_search</code>)
            e mostra o que volta: a <b>Page oficial</b>, só o que a Ontology <b>aprendeu</b> com o uso (e de qual tabela), ou nada.
            Também marca o termo <b>ambíguo</b>: o mesmo nome definido de jeitos diferentes por áreas diferentes, como
            "receita" em Vendas e em Finanças.</p>
        </div>
      </div>
      <WorkspaceBox ws={ws} setWs={setWs} cfg={cfg} compact />
      <div className="term-input">
        <label>Termos <small>um por linha; depois de "|", a Page ou o ativo esperado (opcional)</small></label>
        <textarea id="terms" rows={6} value={text} placeholder={EXEMPLO} onChange={(e) => setText(e.target.value)} />
        <div className="val-run">
          <button className="btn btn-lava" id="terms-run" onClick={run} disabled={running}>
            {running ? <Loader2 size={16} className="spin" /> : <Search size={16} />} Buscar na Ontology de {wsLabel(ws)}
          </button>
          {!text && <button className="btn btn-ghost" onClick={() => setText(EXEMPLO)}>Usar exemplo</button>}
          {running && <span className="muted">Alguns segundos por termo, 4 em paralelo…</span>}
        </div>
      </div>
      {err && <div className="err">{err}</div>}
      {res && (
        <div className="val-out" id="terms-out">
          <div className="acc">
            <div className={`acc-ring t-${scoreTone(res.official_pct)}`} style={{ ['--p' as any]: `${res.official_pct ?? 0}%` }}><span>{res.official_pct ?? '—'}%</span></div>
            <div>
              <b>Termos com definição oficial</b>
              <div className="acc-stats">
                <span><b>{res.counts.page_oficial ?? 0}/{n}</b> com Page num Domain</span>
                {(res.counts.page_sem_dominio ?? 0) > 0 && <span><b>{res.counts.page_sem_dominio}</b> com Page sem Domain</span>}
                {(res.counts.page_outro_dominio ?? 0) > 0 && <span><b>{res.counts.page_outro_dominio}</b> com Page em Domain de outro assunto</span>}
                {(res.counts.page_diferente ?? 0) > 0 && <span><b>{res.counts.page_diferente}</b> com outra Page no lugar da esperada</span>}
                {(res.counts.erro ?? 0) > 0 && <span><b>{res.counts.erro}</b> com erro na busca</span>}
                <span><b>{amb}</b> ambíguo(s)</span>
                <span><b>{(res.counts.so_aprendido ?? 0) + (res.counts.so_relacionado ?? 0) + (res.counts.nada ?? 0)}</b> sem definição oficial</span>
                <span>{res.workspace}</span>
              </div>
              <p>Termo ambíguo se resolve com uma Page por área, a área no título e cada uma no seu Domain, com dono; sinônimos que
                não colidem; medidas com nome próprio na Metric View; e, nas instruções do workspace de consumo, pedir a área quando
                a pergunta não disser.</p>
            </div>
          </div>
          {res.results.map((r, i) => {
            const v = VERDICT[r.verdict] ?? VERDICT.erro
            return (
              <div className={`term-card v-${v.cls}`} key={i}>
                <div className="bubble-top"><b className="term-name">{r.term}</b>
                  <span className={`pill st-${v.cls}`}><v.Icon size={12} /> {v.label}</span>
                  {r.expected && <span className={`pill st-${r.expected_found ? 'ok' : 'falha'}`}>esperado: {r.expected}</span>}
                </div>
                <div className="verdict-detail">{r.detail}</div>
                {r.how && <div className="how"><b>Como resolver:</b> {r.how}</div>}
                {r.pages.length > 0 && (
                  <div className="src-row"><small>Pages</small>
                    {r.pages.map((p, k) => (
                      <span key={k} className={`src ${p.match ? 'src-curado' : ''}`} title={p.description}>
                        <BookOpen size={12} /> {p.title}{p.domain ? <small><Layers size={10} /> {p.domain}</small> : <small>sem domínio</small>}
                      </span>
                    ))}
                  </div>
                )}
                {r.snippets.length > 0 && (
                  <div className="src-row"><small>Aprendido</small>
                    {r.snippets.map((s, k) => (
                      <span key={k} className={`src ${s.scope === 'bruto' || s.scope === 'fora' ? 'src-fora' : s.scope === 'curado' ? 'src-curado' : ''}`} title={s.headline}>
                        <CircleHelp size={12} /> {s.asset.split('.').slice(-2).join('.') || s.asset_type}
                        {SCOPE[s.scope] && <small>{SCOPE[s.scope]}</small>}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
