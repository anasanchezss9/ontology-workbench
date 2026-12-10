// Símbolos do app: o do Ontology (um grafo de conceitos ligados) e o do Genie (a estrela de faíscas).

export function OntologyMark({ size = 28, animated = false }: { size?: number; animated?: boolean }) {
  const nodes = [
    [32, 10], [54, 24], [50, 50], [24, 56], [8, 34], [32, 33],
  ]
  const edges = [[5, 0], [5, 1], [5, 2], [5, 3], [5, 4], [0, 1], [1, 2], [2, 3], [3, 4], [4, 0]]
  return (
    <svg width={size} height={size} viewBox="0 0 64 64" className={animated ? 'onto-mark onto-anim' : 'onto-mark'}>
      {edges.map(([a, b], i) => (
        <line key={i} x1={nodes[a][0]} y1={nodes[a][1]} x2={nodes[b][0]} y2={nodes[b][1]}
          stroke={i < 5 ? '#FF3621' : 'currentColor'} strokeOpacity={i < 5 ? 0.9 : 0.35} strokeWidth={i < 5 ? 2.4 : 1.6} />
      ))}
      {nodes.map(([x, y], i) => (
        <circle key={i} cx={x} cy={y} r={i === 5 ? 7 : 4.6} fill={i === 5 ? '#FF3621' : 'currentColor'}
          className={animated ? `pulse p${i}` : undefined} />
      ))}
    </svg>
  )
}

export function GenieMark({ size = 22, color = '#FF3621' }: { size?: number; color?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" className="genie-mark">
      <path d="M12 2.5c.5 4.2 2.8 6.6 7 7.1-4.2.5-6.5 2.9-7 7.1-.5-4.2-2.8-6.6-7-7.1 4.2-.5 6.5-2.9 7-7.1Z" fill={color} />
      <path d="M19 14.5c.25 2 1.3 3.1 3.3 3.4-2 .25-3.05 1.35-3.3 3.35-.25-2-1.3-3.1-3.3-3.35 2-.3 3.05-1.4 3.3-3.4Z" fill={color} opacity=".75" />
      <path d="M5.2 15.8c.2 1.4.95 2.2 2.35 2.4-1.4.2-2.15 1-2.35 2.4-.2-1.4-.95-2.2-2.35-2.4 1.4-.2 2.15-1 2.35-2.4Z" fill={color} opacity=".55" />
    </svg>
  )
}

export function DatabricksMark({ size = 24 }: { size?: number }) {
  return <img src="/static/brand/databricks-icon.svg" width={size} height={size * 1.1} alt="Databricks" />
}

// Grafo de fundo da tela inicial: nós que pulsam e linhas que se desenham.
export function OntologyBackdrop() {
  const pts = [
    [80, 60], [220, 30], [360, 90], [520, 40], [660, 110], [800, 50], [940, 120], [1080, 60],
    [140, 180], [300, 220], [460, 170], [620, 240], [780, 190], [960, 250], [1120, 200],
    [60, 300], [240, 330], [420, 300], [600, 350], [760, 320], [920, 360], [1100, 320],
  ]
  const links: [number, number][] = []
  pts.forEach((_, i) => {
    if (i + 1 < pts.length && (i + 1) % 8 !== 0) links.push([i, i + 1])
    if (i + 7 < pts.length) links.push([i, i + 7])
  })
  return (
    <svg className="backdrop" viewBox="0 0 1200 400" preserveAspectRatio="xMidYMid slice" aria-hidden>
      {links.map(([a, b], i) => (
        <line key={i} x1={pts[a][0]} y1={pts[a][1]} x2={pts[b][0]} y2={pts[b][1]}
          className="bd-line" style={{ animationDelay: `${(i % 9) * 0.35}s` }} />
      ))}
      {pts.map(([x, y], i) => (
        <circle key={i} cx={x} cy={y} r={i % 5 === 0 ? 6 : 3.5} className={i % 5 === 0 ? 'bd-node hot' : 'bd-node'}
          style={{ animationDelay: `${(i % 7) * 0.4}s` }} />
      ))}
    </svg>
  )
}
