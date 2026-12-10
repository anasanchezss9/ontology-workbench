import { ArrowLeftRight, FolderOpen, History as HistoryIcon, Lock, RefreshCw, Trash2, Users } from 'lucide-react'
import { useState } from 'react'
import { ScanHistory, ScanMeta, Visibility, scoreTone, short } from '../api'

export function when(iso: string) {
  return new Date(iso).toLocaleString('pt-BR', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' })
}

export function ago(iso: string) {
  const min = Math.round((Date.now() - new Date(iso).getTime()) / 60000)
  if (min < 2) return 'agora há pouco'
  if (min < 60) return `há ${min} min`
  const h = Math.round(min / 60)
  if (h < 24) return `há ${h} h`
  const d = Math.round(h / 24)
  return `há ${d} ${d === 1 ? 'dia' : 'dias'}`
}

export const VIS_LABEL: Record<Visibility, string> = { private: 'Só você', shared: 'Compartilhado' }

function domain(s: ScanMeta) {
  const names = s.schemas.map((x) => (x.endsWith('.*') ? x : short(x)))
  return names.length <= 3 ? names.join(', ') : `${names.slice(0, 3).join(', ')} +${names.length - 3}`
}

type Filter = 'all' | 'mine' | 'shared'

export default function History({ hist, loading, currentId, compact, onOpen, onCompare, onVisibility, onDelete, onRefresh }: {
  hist: ScanHistory | null; loading: boolean; currentId?: number; compact?: boolean
  onOpen: (id: number) => void; onCompare?: (id: number) => void
  onVisibility: (id: number, v: Visibility) => void; onDelete: (id: number) => void; onRefresh: () => void
}) {
  const [filter, setFilter] = useState<Filter>('all')
  const [all, setAll] = useState(false)
  if (hist && !hist.enabled) {
    return compact ? null : <div className="empty">Histórico desligado: este app não tem o recurso Lakebase.</div>
  }
  const items = (hist?.items ?? []).filter((s) => filter === 'all' || (filter === 'mine' ? s.mine : !s.mine))
  const shown = compact && !all ? items.slice(0, 5) : items
  const others = (hist?.items ?? []).filter((s) => !s.mine).length

  return (
    <div className={`hist ${compact ? 'compact' : 'card'}`} id="history">
      <div className="hist-head">
        <div>
          <div className="card-kicker"><HistoryIcon size={14} /> Scans anteriores</div>
          <p>Abra um resultado salvo sem rodar o scan de novo. Compartilhados aparecem para quem tem acesso a todos os schemas e
            Genie Agents do scan.</p>
        </div>
        <div className="hist-tools">
          <div className="seg">
            <button className={filter === 'all' ? 'on' : ''} onClick={() => setFilter('all')}>Todos</button>
            <button className={filter === 'mine' ? 'on' : ''} onClick={() => setFilter('mine')}>Meus</button>
            <button className={filter === 'shared' ? 'on' : ''} onClick={() => setFilter('shared')}>
              Compartilhados comigo{others ? <span>{others}</span> : null}
            </button>
          </div>
          <button className="icon-btn" title="Atualizar" onClick={onRefresh} disabled={loading}>
            <RefreshCw size={15} className={loading ? 'spin' : ''} />
          </button>
        </div>
      </div>
      {hist?.error && <div className="err">Não foi possível ler o histórico: {hist.error}</div>}
      {loading && !hist && <div className="shimmer-list">{[0, 1, 2].map((i) => <div key={i} className="shimmer" />)}</div>}
      {hist && !items.length && !hist.error && (
        <div className="empty">{filter === 'shared' ? 'Ninguém compartilhou um scan que você possa ver.' : 'Nenhum scan salvo ainda. Os próximos ficam guardados aqui.'}</div>
      )}
      {shown.length > 0 && (
        <table className="hist-table">
          <thead>
            <tr><th>Quando</th><th>Domínio</th><th>Nota</th><th>Quem rodou</th><th>Quem vê</th><th /></tr>
          </thead>
          <tbody>
            {shown.map((s) => {
              const tone = scoreTone(s.overall)
              const open = s.id === currentId
              return (
                <tr key={s.id} className={open ? 'on' : ''}>
                  <td><b>{when(s.created_at)}</b><small>{ago(s.created_at)}</small></td>
                  <td title={s.scope_schemas.join('\n')}>
                    <span className="mono">{domain(s)}</span>
                    <small>{s.scope_schemas.length} schemas{s.space_ids.length ? ` · ${s.space_ids.length} Genie Agent${s.space_ids.length > 1 ? 's' : ''}` : ''}</small>
                  </td>
                  <td><span className={`pill st-${tone === 'na' ? 'sem_acesso' : tone}`}>{s.overall ?? '–'}/100</span></td>
                  <td>{s.mine ? <b>Você</b> : s.owner}</td>
                  <td>
                    {s.mine ? (
                      <button className={`vis-btn ${s.visibility}`} title="Clique para mudar quem vê"
                        onClick={() => onVisibility(s.id, s.visibility === 'shared' ? 'private' : 'shared')}>
                        {s.visibility === 'shared' ? <Users size={13} /> : <Lock size={13} />} {VIS_LABEL[s.visibility]}
                      </button>
                    ) : <span className="vis-btn shared static"><Users size={13} /> Compartilhado</span>}
                  </td>
                  <td><div className="hist-actions">
                    <button className="btn btn-navy sm" onClick={() => onOpen(s.id)} disabled={open}>
                      <FolderOpen size={14} /> {open ? 'Aberto' : 'Abrir'}
                    </button>
                    {onCompare && currentId !== undefined && !open && (
                      <button className="btn btn-ghost sm" title="Mostra este scan como o anterior na Visão geral" onClick={() => onCompare(s.id)}>
                        <ArrowLeftRight size={14} /> Comparar
                      </button>
                    )}
                    {s.mine && (
                      <button className="icon-btn" title="Excluir" onClick={() => {
                        if (confirm(`Excluir o scan de ${when(s.created_at)}? Não dá para desfazer.`)) onDelete(s.id)
                      }}><Trash2 size={15} /></button>
                    )}
                  </div></td>
                </tr>
              )
            })}
          </tbody>
        </table>
      )}
      {compact && items.length > 5 && (
        <button className="chip-toggle dark" onClick={() => setAll(!all)}>{all ? 'mostrar menos' : `ver os ${items.length} scans`}</button>
      )}
    </div>
  )
}
