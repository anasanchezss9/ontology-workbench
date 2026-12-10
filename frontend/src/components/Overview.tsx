import { ArrowUpRight, BadgeCheck, Columns3, Database, Gauge, Layers, ShieldAlert, Sparkles, TrendingUp } from 'lucide-react'
import { useEffect, useState } from 'react'
import { PolarAngleAxis, PolarGrid, PolarRadiusAxis, Radar, RadarChart, ResponsiveContainer } from 'recharts'
import { Scan, scoreTone } from '../api'

function useCountUp(target: number, ms = 1100) {
  const [v, setV] = useState(0)
  useEffect(() => {
    const t0 = performance.now()
    let raf = 0
    const step = (t: number) => {
      const k = Math.min(1, (t - t0) / ms)
      setV(Math.round(target * (1 - Math.pow(1 - k, 3))))
      if (k < 1) raf = requestAnimationFrame(step)
    }
    raf = requestAnimationFrame(step)
    return () => cancelAnimationFrame(raf)
  }, [target, ms])
  return v
}

const TONE_COLOR: Record<string, string> = { ok: '#00A972', parcial: '#FFAB00', falha: '#FF3621', na: '#98A4AA' }

export function ScoreRing({ value, prev }: { value: number; prev?: number }) {
  const v = useCountUp(value)
  const r = 78, c = 2 * Math.PI * r
  const tone = scoreTone(value)
  return (
    <div className="ring-wrap" id="score-ring">
      <svg width="190" height="190" viewBox="0 0 190 190">
        <circle cx="95" cy="95" r={r} className="ring-bg" />
        <circle cx="95" cy="95" r={r} className="ring-fg" stroke={TONE_COLOR[tone]}
          strokeDasharray={c} strokeDashoffset={c * (1 - v / 100)} transform="rotate(-90 95 95)" />
      </svg>
      <div className="ring-center">
        <div className="ring-value" style={{ color: TONE_COLOR[tone] }}>{v}</div>
        <div className="ring-sub">de 100</div>
      </div>
      {prev != null && prev !== value && (
        <div className={`delta ${value > prev ? 'up' : 'down'}`} id="score-delta">
          <TrendingUp size={13} /> {value > prev ? '+' : ''}{value - prev} pts vs. scan anterior
        </div>
      )}
    </div>
  )
}

export function LayerStairs({ scan, prev, onPick }: { scan: Scan; prev?: Scan | null; onPick: (layer: number) => void }) {
  const icons = [Database, Columns3, Layers, BadgeCheck, ShieldAlert, Gauge]
  return (
    <div className="stairs" id="ladder">
      {scan.layers.map((l, i) => {
        const Icon = icons[i]
        const tone = scoreTone(l.score)
        const p = prev?.layers[i]?.score
        return (
          <button key={l.layer} className={`stair tone-${tone}`} data-layer={l.layer} onClick={() => onPick(l.layer)}
            style={{ animationDelay: `${i * 90}ms`, minHeight: 168 + i * 14 }}>
            <div className="stair-top">
              <span className="stair-n">{l.layer}</span>
              <Icon size={16} />
            </div>
            <div className="stair-name">{l.name}</div>
            <div className="stair-score">
              {l.score ?? '—'}
              {p != null && l.score != null && p !== l.score && (
                <span className={`mini-delta ${l.score > p ? 'up' : 'down'}`}>{l.score > p ? '+' : ''}{l.score - p}</span>
              )}
            </div>
            <div className="stair-bar"><i style={{ height: `${Math.max(6, l.score ?? 0)}%` }} /></div>
            <ArrowUpRight size={14} className="stair-go" />
          </button>
        )
      })}
    </div>
  )
}

export function LayerRadar({ scan, prev }: { scan: Scan; prev?: Scan | null }) {
  const names = ['Fundação', 'Metadados', 'Semântica', 'Ativos', 'Governança', 'Avaliação']
  const data = scan.layers.map((l, i) => ({
    camada: `${l.layer} ${names[i]}`, nota: l.score ?? 0, antes: prev?.layers[i]?.score ?? undefined,
  }))
  return (
    <div className="radar">
      <ResponsiveContainer width="100%" height={250}>
        <RadarChart data={data} outerRadius="64%" margin={{ top: 4, right: 30, bottom: 4, left: 30 }}>
          <PolarGrid stroke="#D9DEE0" />
          <PolarAngleAxis dataKey="camada" tick={{ fill: '#5A6F77', fontSize: 11.5 }} />
          <PolarRadiusAxis domain={[0, 100]} tick={false} axisLine={false} />
          {prev && <Radar dataKey="antes" stroke="#98A4AA" fill="#98A4AA" fillOpacity={0.12} strokeDasharray="4 4" />}
          <Radar dataKey="nota" stroke="#FF3621" fill="#FF3621" fillOpacity={0.22} strokeWidth={2} isAnimationActive />
        </RadarChart>
      </ResponsiveContainer>
    </div>
  )
}

export function Inventory({ scan }: { scan: Scan }) {
  const inv = scan.inventory
  const items: [string, number, any][] = [
    ['Tabelas e views', inv.tabelas, Database], ['Curadas', inv.curadas, BadgeCheck], ['Brutas', inv.brutas, Layers],
    ['Colunas', inv.colunas, Columns3], ['Metric Views', inv.metric_views, Gauge], ['Genie Agents', inv.genie_agents, Sparkles],
    ['Certificadas', inv.certificadas, BadgeCheck],
  ]
  return (
    <div className="inventory">
      {items.map(([k, v, Icon]) => (
        <div className="inv" key={k}>
          <Icon size={16} />
          <div><div className="inv-v">{v}</div><div className="inv-k">{k}</div></div>
        </div>
      ))}
    </div>
  )
}

export function stageText(scan: Scan) {
  const r = scan.reached_layer, L = scan.layers
  if (r < 0) return <>Nenhuma camada com 60+. Comece pela <b>camada 0</b> e pela <b>camada 1</b>.</>
  if (r >= 5) return <>Todas as camadas com 60+. Mantenha a avaliação contínua.</>
  return <>Base sólida até a <b>camada {r} · {L[r].name}</b>. Próximo degrau: <b>camada {r + 1} · {L[r + 1].name}</b>.</>
}
