import { BadgeCheck, BookOpen, Check, ChevronDown, Gauge, Plus, Search, Table2, X } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { GenieMark } from './Marks'

export type AssetGroup = 'agent_scope' | 'mv' | 'page' | 'curado' | 'bruto' | 'agent_other'
export interface AssetItem {
  id: string; name: string; schema: string; group: AssetGroup; certified?: boolean; deprecated?: boolean
}

const GROUPS: { id: AssetGroup; label: string }[] = [
  { id: 'agent_scope', label: 'Genie Agents do escopo' },
  { id: 'mv', label: 'Metric views' },
  { id: 'page', label: 'Pages' },
  { id: 'curado', label: 'Tabelas curadas' },
  { id: 'bruto', label: 'Tabelas brutas' },
  { id: 'agent_other', label: 'Outros Genie Agents do workspace' },
]
type Kind = 'all' | 'agent' | 'mv' | 'page' | 'table'
const KINDS: { id: Kind; label: string; groups: AssetGroup[] }[] = [
  { id: 'all', label: 'Todos', groups: GROUPS.map((g) => g.id) },
  { id: 'agent', label: 'Genie Agents', groups: ['agent_scope', 'agent_other'] },
  { id: 'mv', label: 'Metric views', groups: ['mv'] },
  { id: 'page', label: 'Pages', groups: ['page'] },
  { id: 'table', label: 'Tabelas', groups: ['curado', 'bruto'] },
]

export function AssetIcon({ group, size = 12 }: { group?: AssetGroup; size?: number }) {
  if (group === 'agent_scope' || group === 'agent_other') return <GenieMark size={size} />
  if (group === 'mv') return <Gauge size={size} />
  if (group === 'page') return <BookOpen size={size} />
  return <Table2 size={size} />
}

const haystack = (a: AssetItem) => `${a.name} ${a.id} ${a.schema} ${GROUPS.find((g) => g.id === a.group)?.label}`.toLowerCase()

export default function AssetPicker({ value, onChange, items: base, onSearch }: {
  value: string[]; onChange: (v: string[]) => void; items: AssetItem[]
  onSearch?: (text: string) => Promise<AssetItem[]>
}) {
  const [open, setOpen] = useState(false)
  const [text, setText] = useState('')
  const [kind, setKind] = useState<Kind>('all')
  const [active, setActive] = useState(0)
  // Resultados de busca remota (Pages pela Unity Ontology) e os já escolhidos, para o chip mostrar o nome.
  const [remote, setRemote] = useState<AssetItem[]>([])
  const [buscando, setBuscando] = useState(false)
  useEffect(() => {
    if (!onSearch || !open || text.trim().length < 2) { setBuscando(false); return }
    setBuscando(true)
    const t = setTimeout(() => {
      onSearch(text.trim()).then((r) => setRemote((old) => {
        const m = new Map(old.map((a) => [a.id.toLowerCase(), a]))
        r.forEach((a) => m.set(a.id.toLowerCase(), a))
        return [...m.values()]
      })).finally(() => setBuscando(false))
    }, 450)
    return () => clearTimeout(t)
  }, [text, open, onSearch])
  const items = useMemo(() => {
    const ids = new Set(base.map((a) => a.id.toLowerCase()))
    return [...base, ...remote.filter((a) => !ids.has(a.id.toLowerCase()))]
  }, [base, remote])
  const box = useRef<HTMLDivElement>(null)
  const search = useRef<HTMLInputElement>(null)
  // Clicar num filtro ou numa linha devolve o foco à busca, para as setas e o Enter continuarem funcionando.
  const refocus = () => search.current?.focus()
  const byId = useMemo(() => new Map(items.map((a) => [a.id.toLowerCase(), a])), [items])

  useEffect(() => {
    if (!open) return
    const close = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false) }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [open])

  useEffect(() => {
    box.current?.querySelector('.ap-row.active')?.scrollIntoView({ block: 'nearest' })
  }, [active])

  const tokens = text.toLowerCase().split(/\s+/).filter(Boolean)
  const match = (a: AssetItem) => tokens.every((t) => haystack(a).includes(t))
  const groups = KINDS.find((k) => k.id === kind)!.groups
  const sections = GROUPS.filter((g) => groups.includes(g.id))
    .map((g) => ({ ...g, rows: items.filter((a) => a.group === g.id && match(a)) }))
    .filter((g) => g.rows.length)
  const flat = sections.flatMap((g) => g.rows)
  const counts = Object.fromEntries(KINDS.map((k) => [k.id, items.filter((a) => k.groups.includes(a.group) && match(a)).length]))
  const exact = text.trim() && items.some((a) => a.id.toLowerCase() === text.trim().toLowerCase())

  const has = (id: string) => value.some((v) => v.toLowerCase() === id.toLowerCase())
  const toggle = (id: string) => onChange(has(id) ? value.filter((v) => v.toLowerCase() !== id.toLowerCase()) : [...value, id])
  const toggleAll = (rows: AssetItem[]) => {
    const all = rows.every((a) => has(a.id))
    onChange(all ? value.filter((v) => !rows.some((a) => a.id.toLowerCase() === v.toLowerCase()))
      : [...value, ...rows.filter((a) => !has(a.id)).map((a) => a.id)])
  }
  // Nome digitado que não está na lista (por exemplo, genie:<título> ou uma tabela fora do scan).
  const addFree = () => { const v = text.trim(); if (v && !has(v)) onChange([...value, v]); setText('') }

  function onKey(e: React.KeyboardEvent) {
    e.stopPropagation()
    if (e.key === 'Escape') { setOpen(false); box.current?.focus(); return }
    if (e.key === 'ArrowDown') { setActive((i) => Math.min(flat.length - 1, i + 1)); e.preventDefault() }
    if (e.key === 'ArrowUp') { setActive((i) => Math.max(0, i - 1)); e.preventDefault() }
    if (e.key === 'Enter') {
      e.preventDefault()
      if (flat[active]) toggle(flat[active].id)
      else addFree()
    }
    if (e.key === 'Backspace' && !text && value.length) onChange(value.slice(0, -1))
  }

  return (
    <div className={`asset-pick ${open ? 'open' : ''}`} ref={box} tabIndex={0} onClick={() => setOpen(true)}
      onKeyDown={(e) => { if (!open && ['Enter', 'ArrowDown', ' '].includes(e.key)) { e.preventDefault(); setOpen(true) } }}>
      {value.map((v) => {
        const a = byId.get(v.toLowerCase())
        return (
          <span key={v} className={`chip ${a?.group.startsWith('agent') || v.startsWith('genie:') ? 'chip-genie' : a?.group === 'mv' ? 'chip-mv' : a?.group === 'page' || v.startsWith('page:') ? 'chip-page' : ''}`} title={v}>
            <AssetIcon group={a?.group ?? (v.startsWith('genie:') ? 'agent_other' : v.startsWith('page:') ? 'page' : undefined)} size={11} />
            {a?.name ?? (v.startsWith('genie:') ? v.slice(6) : v.startsWith('page:') ? v.slice(5) : v.split('.').pop())}
            <button onClick={(e) => { e.stopPropagation(); toggle(v) }} aria-label="remover"><X size={11} /></button>
          </span>
        )
      })}
      <span className="ap-placeholder">{value.length ? '+ asset' : 'Tabela, metric view, Page ou Genie Agent'}</span>
      <ChevronDown size={14} className="ap-caret" />

      {open && (
        <div className="ap-pop" onClick={(e) => e.stopPropagation()}>
          <div className="ap-search">
            <Search size={14} />
            <input ref={search} autoFocus value={text} placeholder="Buscar por nome, schema ou tipo" onKeyDown={onKey}
              onChange={(e) => { setText(e.target.value); setActive(0) }} />
            {text && <button className="icon-btn" onClick={() => { setText(''); refocus() }} aria-label="limpar busca"><X size={13} /></button>}
          </div>
          <div className="ap-kinds">
            {KINDS.map((k) => (
              <button key={k.id} className={kind === k.id ? 'on' : ''} onClick={() => { setKind(k.id); setActive(0); refocus() }}>
                {k.label} <span>{counts[k.id]}</span>
              </button>
            ))}
          </div>
          <div className="ap-list">
            {sections.map((g) => {
              const all = g.rows.every((a) => has(a.id))
              return (
                <div key={g.id} className="ap-group">
                  <div className="ap-group-head">
                    <span><AssetIcon group={g.id} /> {g.label} <small>{g.rows.length}</small></span>
                    {g.id !== 'page' && <button onClick={() => { toggleAll(g.rows); refocus() }}>{all ? 'Limpar' : tokens.length ? `Selecionar os ${g.rows.length}` : 'Selecionar todos'}</button>}
                  </div>
                  {g.rows.map((a) => {
                    const i = flat.indexOf(a)
                    const on = has(a.id)
                    return (
                      <button key={a.id} className={`ap-row ${on ? 'on' : ''} ${i === active ? 'active' : ''}`}
                        onMouseEnter={() => setActive(i)} onClick={() => { toggle(a.id); refocus() }}>
                        <span className="ap-check">{on && <Check size={12} />}</span>
                        <span className="ap-name">
                          <b>{a.name}</b>
                          <small>{a.group.startsWith('agent') ? a.id.slice(6) : a.schema}</small>
                        </span>
                        {a.certified && <span className="ap-badge cert"><BadgeCheck size={11} /> certificada</span>}
                        {a.deprecated && <span className="ap-badge dep">depreciada</span>}
                      </button>
                    )
                  })}
                </div>
              )
            })}
            {buscando && <div className="ap-empty">Buscando Pages na Unity Ontology…</div>}
            {!flat.length && !buscando && <div className="ap-empty">Nada encontrado para “{text}”.{onSearch && text.trim().length < 2 ? ' Digite 2 letras ou mais para buscar Pages.' : ''}</div>}
          </div>
          <div className="ap-foot">
            <span>{value.length} selecionado{value.length === 1 ? '' : 's'}</span>
            {text.trim() && !exact && (!flat.length || /[.:]/.test(text)) && (
              <button className="btn btn-ghost sm" onClick={addFree} title="Para um asset fora do scan, como genie:<título> ou page:<título>">
                <Plus size={13} /> Usar “{text.trim()}”
              </button>
            )}
            {value.length > 0 && <button className="btn btn-ghost sm" onClick={() => onChange([])}>Limpar</button>}
            <button className="btn btn-navy sm" onClick={() => setOpen(false)}>Concluir</button>
          </div>
        </div>
      )}
    </div>
  )
}
