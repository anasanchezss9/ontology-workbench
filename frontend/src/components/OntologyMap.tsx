import { BadgeCheck, FileText, Gauge, KeyRound, Shield, Sparkles, Table2, X } from 'lucide-react'
import { useMemo, useState } from 'react'
import { GEdge, GNode, Scan, short } from '../api'

const W = 196, H = 50, GAP_Y = 22, COL_W = 250, PAD = 24
const DIM_RE = /^(dim|dimensao|dm|d)_/i
// Acima disso (catalogo.* ou muitos schemas) o mapa mostra só as tabelas mais relevantes de cada coluna.
const MAX_FULL = 60, MAX_COL = 14, MAX_RAW_COLS = 3

interface Placed extends GNode { x: number; y: number; col: number }

function layout(nodes: GNode[], edges: GEdge[]) {
  const tables = nodes.filter((n) => n.kind !== 'genie')
  const big = tables.length > MAX_FULL
  const genieRead = new Set(edges.filter((e) => e.genie).map((e) => e.to))
  const degree: Record<string, number> = {}
  edges.forEach((e) => { degree[e.from] = (degree[e.from] || 0) + 1; degree[e.to] = (degree[e.to] || 0) + 1 })
  const rank = (n: GNode) => (genieRead.has(n.id) ? 1e6 : 0) + (n.certified ? 1e5 : 0)
    + (n.type === 'METRIC_VIEW' ? 1e4 : 0) + n.consumers * 100 + (degree[n.id] || 0)
  const top = (items: GNode[]) => big ? [...items].sort((a, b) => rank(b) - rank(a)).slice(0, MAX_COL) : items

  const rawNodes = nodes.filter((n) => n.kind === 'bruto')
  const raw = [...new Set(rawNodes.map((n) => n.schema))].sort()
  const cols: { title: string; sub: string; items: GNode[] }[] = raw.length > MAX_RAW_COLS
    ? [{ title: `camada bruta · ${raw.length} schemas`, sub: 'camada bruta', items: top(rawNodes) }]
    : raw.map((s) => ({ title: short(s), sub: 'camada bruta', items: top(rawNodes.filter((n) => n.schema === s)) }))
  const cur = nodes.filter((n) => n.kind === 'curado')
  cols.push({ title: 'curado · fatos e métricas', sub: 'consumo', items: top(cur.filter((n) => !DIM_RE.test(n.name))) })
  cols.push({ title: 'curado · dimensões', sub: 'entidades', items: top(cur.filter((n) => DIM_RE.test(n.name))) })
  cols.push({ title: 'Genie Agents', sub: 'quem pergunta', items: top(nodes.filter((n) => n.kind === 'genie')) })
  const real = cols.filter((c) => c.items.length)
  const shown = real.reduce((s, c) => s + c.items.filter((n) => n.kind !== 'genie').length, 0)
  const maxN = Math.max(...real.map((c) => c.items.length))
  const height = PAD * 2 + 34 + maxN * (H + GAP_Y)
  const placed: Placed[] = []
  real.forEach((c, ci) => {
    const total = c.items.length * (H + GAP_Y) - GAP_Y
    const top = 34 + PAD + ((maxN * (H + GAP_Y) - GAP_Y) - total) / 2
    c.items.sort((a, b) => a.name.localeCompare(b.name)).forEach((n, i) => {
      placed.push({ ...n, x: PAD + ci * COL_W, y: top + i * (H + GAP_Y), col: ci })
    })
  })
  return { placed, cols: real, width: PAD * 2 + (real.length - 1) * COL_W + W, height,
    shown, total: tables.length, big }
}

function edgePath(a: Placed, b: Placed) {
  const ay = a.y + H / 2, by = b.y + H / 2
  if (a.col === b.col) {
    const x = a.x + W, bend = 70
    return `M ${x} ${ay} C ${x + bend} ${ay}, ${x + bend} ${by}, ${x} ${by}`
  }
  const [s, t] = a.x < b.x ? [a, b] : [b, a]
  const sx = s.x + W, tx = t.x, sy = s === a ? ay : by, ty = s === a ? by : ay
  const dx = (tx - sx) * 0.5
  return `M ${sx} ${sy} C ${sx + dx} ${sy}, ${tx - dx} ${ty}, ${tx} ${ty}`
}

function edgeClass(e: GEdge, from?: Placed, to?: Placed) {
  if (e.genie) return to?.kind === 'bruto' ? 'e-genie-raw' : 'e-genie'
  if (e.metric) return 'e-metric'
  return e.declared ? 'e-fk' : 'e-missing'
}

function NodeIcon({ n }: { n: GNode }) {
  if (n.kind === 'genie') return <Sparkles size={15} />
  if (n.type === 'METRIC_VIEW') return <Gauge size={15} />
  return <Table2 size={15} />
}

export default function OntologyMap({ scan }: { scan: Scan }) {
  const { placed, cols, width, height, shown, total, big } = useMemo(
    () => layout(scan.graph.nodes, scan.graph.edges), [scan])
  const byId = useMemo(() => Object.fromEntries(placed.map((p) => [p.id, p])), [placed])
  const [hover, setHover] = useState<string | null>(null)
  const [sel, setSel] = useState<string | null>(null)
  const focus = hover ?? sel
  const linked = useMemo(() => {
    if (!focus) return null
    const s = new Set([focus])
    scan.graph.edges.forEach((e) => { if (e.from === focus) s.add(e.to); if (e.to === focus) s.add(e.from) })
    return s
  }, [focus, scan])

  const selNode = sel ? byId[sel] : null
  const issues = useMemo(() => {
    if (!selNode) return []
    const key = selNode.id.replace('genie:', '')
    return scan.checks.flatMap((c) => c.evidence
      .filter((e) => e.objeto.toLowerCase().startsWith(key) || e.objeto.includes(key) || (selNode.kind === 'genie' && e.objeto.includes(selNode.name)))
      .map((e) => ({ id: c.id, title: c.title, status: c.status, detalhe: e.detalhe })))
  }, [selNode, scan])

  const missing = scan.graph.edges.filter((e) => !e.declared).length
  const genieRaw = scan.graph.edges.filter((e) => e.genie && byId[e.to]?.kind === 'bruto').length

  return (
    <div className="map-card" id="ontology-map">
      <div className="map-head">
        <div>
          <h3>Mapa do domínio</h3>
          <p>Como o Genie Ontology enxerga este domínio: tabelas, relacionamentos e quem consome cada uma.</p>
        </div>
        <div className="map-stats">
          <span className="ms bad">{missing} relacionamento(s) sem FK</span>
          {genieRaw > 0 && <span className="ms bad">{genieRaw} leitura(s) do Genie na camada bruta</span>}
        </div>
      </div>
      {big && (
        <div className="map-note" id="map-note">
          Escopo grande: o mapa mostra {shown} de {total} tabelas, priorizando as lidas por Genie Agents, as certificadas,
          as Metric Views e as mais consumidas. Os checks e a nota consideram todas. Para o mapa completo de um domínio,
          rode o scan só com os schemas dele.
        </div>
      )}
      <div className="map-body">
        <div className="map-scroll">
          <svg width={width} height={height} className="map-svg">
            <defs>
              <marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                <path d="M 0 0 L 10 5 L 0 10 z" fill="#1B3139" />
              </marker>
            </defs>
            {cols.map((c, i) => (
              <g key={c.title}>
                <rect x={PAD + i * COL_W - 10} y={10} width={W + 20} height={height - 20} rx={14} className="col-bg" />
                <text x={PAD + i * COL_W} y={34} className="col-title">{c.title}</text>
              </g>
            ))}
            {scan.graph.edges.map((e, i) => {
              const a = byId[e.from], b = byId[e.to]
              if (!a || !b) return null
              const dim = linked && !(linked.has(e.from) && linked.has(e.to))
              return (
                <path key={i} d={edgePath(a, b)} className={`edge ${edgeClass(e, a, b)} ${dim ? 'dim' : ''}`}
                  style={{ animationDelay: `${Math.min(i, 40) * 60}ms` }}>
                  <title>{`${a.name} → ${b.name}${e.column ? ` (${e.column})` : ''}${e.declared ? '' : ' · sem FK declarada'}`}</title>
                </path>
              )
            })}
            {placed.map((n, i) => {
              const dim = linked && !linked.has(n.id)
              return (
                <g key={n.id} transform={`translate(${n.x},${n.y})`} className={`node k-${n.kind} ${dim ? 'dim' : ''} ${sel === n.id ? 'sel' : ''}`}
                  data-node={n.name} onMouseEnter={() => setHover(n.id)} onMouseLeave={() => setHover(null)}
                  onClick={() => setSel(sel === n.id ? null : n.id)} style={{ animationDelay: `${Math.min(i, 60) * 45}ms` }}>
                  <rect width={W} height={H} rx={11} className="node-box" />
                  <foreignObject x={10} y={7} width={W - 18} height={H - 12}>
                    <div className="node-inner">
                      <div className="node-name"><NodeIcon n={n} /><span>{n.name}</span></div>
                      <div className="node-badges">
                        {n.kind !== 'genie' && <span className={n.described ? 'b on' : 'b off'} title="descrição"><FileText size={11} /></span>}
                        {n.kind !== 'genie' && n.type !== 'METRIC_VIEW' && <span className={n.pk ? 'b on' : 'b off'} title="chave primária"><KeyRound size={11} /></span>}
                        {n.certified && <span className="b cert" title="certificada"><BadgeCheck size={11} /></span>}
                        {n.pii > 0 && <span className="b pii" title="dado pessoal"><Shield size={11} />{n.pii}</span>}
                        {n.kind !== 'genie' && <span className="b-txt">{n.columns} col</span>}
                      </div>
                    </div>
                  </foreignObject>
                </g>
              )
            })}
          </svg>
        </div>
        {selNode && (
          <aside className="map-side">
            <button className="icon-btn" onClick={() => setSel(null)}><X size={16} /></button>
            <div className={`side-kind k-${selNode.kind}`}>{selNode.kind === 'genie' ? 'Genie Agent' : selNode.kind === 'bruto' ? 'Camada bruta' : 'Camada curada'}</div>
            <h4>{selNode.name}</h4>
            <div className="side-schema">{selNode.schema}</div>
            <ul className="side-facts">
              {selNode.kind !== 'genie' && <li className={selNode.described ? 'ok' : 'bad'}>{selNode.described ? 'Tem descrição' : 'Sem descrição útil'}</li>}
              {selNode.kind !== 'genie' && selNode.type !== 'METRIC_VIEW' && <li className={selNode.pk ? 'ok' : 'bad'}>{selNode.pk ? 'PK declarada' : 'Sem PK'}</li>}
              {selNode.kind !== 'genie' && <li className={selNode.certified ? 'ok' : 'warn'}>{selNode.certified ? 'Certificada' : 'Não certificada'}</li>}
              {selNode.pii > 0 && <li className="warn">{selNode.pii} coluna(s) com dado pessoal</li>}
            </ul>
            <div className="side-issues-title">O que o scan apontou</div>
            <div className="side-issues">
              {issues.length ? issues.slice(0, 12).map((x, i) => (
                <div key={i} className={`side-issue st-${x.status}`}><b>{x.id}</b> {x.title}<span>{x.detalhe}</span></div>
              )) : <div className="muted">Nada pendente para este objeto.</div>}
            </div>
          </aside>
        )}
      </div>
      <div className="legend">
        <span><i className="lg e-fk" />FK declarada</span>
        <span><i className="lg e-missing" />relacionamento provável sem FK</span>
        <span><i className="lg e-metric" />Metric View sobre a tabela</span>
        <span><i className="lg e-genie" />Genie lê a tabela</span>
        <span><i className="lg e-genie-raw" />Genie lê a camada bruta</span>
      </div>
    </div>
  )
}
