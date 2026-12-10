import { ClipboardCheck, Download, History as HistoryIcon, LayoutDashboard, ListChecks, Lock, Play, RefreshCw, Route, Stethoscope, Users, Wand2 } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { Config, SavedScan, Scan, ScanHistory, ScanMeta, Visibility, api, job } from './api'
import ScanDiff from './components/Compare'
import Diagnostics from './components/Diagnostics'
import { AiPlan, Checklist, ScanProgress, Toast, Toasts, loadManual } from './components/Extras'
import FixStudio from './components/FixStudio'
import History, { VIS_LABEL, ago, when } from './components/History'
import { DatabricksMark, GenieMark, OntologyBackdrop, OntologyMark } from './components/Marks'
import OntologyMap from './components/OntologyMap'
import { Inventory, LayerRadar, LayerStairs, ScoreRing, stageText } from './components/Overview'
import { gravarRoteiroNaUrl, lerRoteiroDaUrl, Roteiro } from './components/Roteiro'
import Validator from './components/Validator'
import { PASSOS } from './roteiro'

type Tab = 'overview' | 'diag' | 'val' | 'fix' | 'plan' | 'man' | 'hist'
const TABS: [Tab, string, any][] = [
  ['overview', 'Visão geral', LayoutDashboard], ['diag', 'Diagnóstico', Stethoscope], ['val', 'Validar no Genie', ClipboardCheck],
  ['fix', 'Corrigir', Wand2], ['plan', 'Plano com IA', null], ['man', 'Checklist manual', ListChecks], ['hist', 'Scans anteriores', HistoryIcon],
]
const LAYERS = ['Fundação', 'Metadados', 'Semântica', 'Ativos', 'Governança', 'Avaliação']

const sameScope = (a: string[], b: string[]) => a.length === b.length && a.every((x) => b.includes(x))
const metaOf = ({ result: _r, overrides: _o, ...m }: SavedScan): ScanMeta => m
const INICIO = lerRoteiroDaUrl(PASSOS.length)
const tabOfStep = (n: number): Tab => (PASSOS[n - 1].aba === 'inicio' ? 'overview' : PASSOS[n - 1].aba as Tab)

export default function App() {
  const [cfg, setCfg] = useState<Config | null>(null)
  const [schemas, setSchemas] = useState('')
  const [spaces, setSpaces] = useState('')
  const [overrides, setOverrides] = useState<Record<string, string>>({})
  const [scan, setScan] = useState<Scan | null>(null)
  const [prev, setPrev] = useState<Scan | null>(null)
  const [scanning, setScanning] = useState<number | null>(null)
  const [err, setErr] = useState('')
  const [tab, setTab] = useState<Tab>(() => (INICIO.ativo ? tabOfStep(INICIO.passo) : 'overview'))
  const [layer, setLayer] = useState<number | null>(null)
  const [fixId, setFixId] = useState<string | null>(null)
  const [focusCheck, setFocusCheck] = useState<string | null>(null)
  const [roteiro, setRoteiro] = useState(INICIO.ativo)
  const [passo, setPasso] = useState(INICIO.passo)
  const roteiroAbriuScan = useRef(false)
  const [toasts, setToasts] = useState<Toast[]>([])
  const [manual, setManual] = useState(loadManual)
  const [dirty, setDirty] = useState(false)
  const [allChips, setAllChips] = useState(false)
  const [hist, setHist] = useState<ScanHistory | null>(null)
  const [histLoading, setHistLoading] = useState(false)
  // Registro salvo do scan na tela; fromHistory = aberto do histórico, não rodado agora.
  const [meta, setMeta] = useState<ScanMeta | null>(null)
  const [fromHistory, setFromHistory] = useState(false)
  const [share, setShare] = useState(false)

  const toast = useCallback((msg: string, tone: 'ok' | 'bad' = 'ok') => {
    const id = Date.now() + Math.random()
    setToasts((t) => [...t, { id, msg, tone }])
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 4800)
  }, [])

  const loadHistory = useCallback(async (): Promise<ScanHistory | null> => {
    setHistLoading(true)
    try {
      const h = await api<ScanHistory>('/api/scans')
      setHist(h)
      return h
    } catch (e: any) {
      setHist({ enabled: true, items: [], error: e.message })
      return null
    } finally { setHistLoading(false) }
  }, [])

  useEffect(() => {
    api<Config>('/api/config').then((c) => {
      setCfg(c)
      setSchemas(localStorage.getItem('owb-last-schemas') || c.default_schemas.join('\n'))
      if (c.default_space) setSpaces(c.default_space)
      if (c.history) loadHistory()
      else setHist({ enabled: false, items: [] })
    }).catch((e) => setErr(e.message))
  }, [loadHistory])

  // O scan salvo mais recente, antes deste e com os mesmos schemas, vira o "anterior" da Visão geral.
  async function autoPrev(current: ScanMeta, items: ScanMeta[]) {
    const older = items.find((s) => s.id !== current.id && s.created_at < current.created_at
      && sameScope(s.scope_schemas, current.scope_schemas))
    if (!older) return false
    try { setPrev((await api<SavedScan>(`/api/scans/${older.id}`)).result); return true } catch { return false }
  }

  async function runScan() {
    const list = schemas.split(/[\n,]/).map((s) => s.trim()).filter(Boolean)
    const sp = spaces.split(/[\n,\s]/).map((s) => s.trim()).filter(Boolean)
    if (!list.length) return setErr('Informe ao menos um schema.')
    setErr(''); setScanning(Date.now())
    try {
      const visibility: Visibility = share ? 'shared' : 'private'
      const res = await job<Scan>('/api/scan', { schemas: list, overrides, spaces: sp, visibility })
      localStorage.setItem('owb-last-schemas', list.join('\n'))
      const saved = res._history && !('error' in res._history) ? res._history : null
      const before = scan
      setScan(res); setDirty(false); setFromHistory(false); setMeta(saved)
      if (!scan) setTab('overview')
      if (res._history && 'error' in res._history) toast(res._history.error, 'bad')
      toast(`Scan concluído em ${res.elapsed_s}s · nota ${res.overall}/100${saved ? ' · salvo no histórico' : ''}`)
      const h = saved ? await loadHistory() : null
      if (!(saved && h && await autoPrev(saved, h.items))) setPrev(before)
    } catch (e: any) { setErr(e.message) } finally { setScanning(null) }
  }

  async function openSaved(id: number) {
    try {
      const s = await api<SavedScan>(`/api/scans/${id}`)
      setScan(s.result); setOverrides(s.overrides || {}); setPrev(null)
      setSchemas(s.schemas.join('\n')); setSpaces(s.spaces.join('\n'))
      setMeta(metaOf(s)); setFromHistory(true); setDirty(false); setLayer(null); setFixId(null); setErr('')
      setTab('overview')
      if (hist) await autoPrev(s, hist.items)
      toast(`Scan de ${when(s.created_at)} aberto`)
    } catch (e: any) { toast(e.message, 'bad') }
  }

  async function compareSaved(id: number) {
    try {
      const s = await api<SavedScan>(`/api/scans/${id}`)
      setPrev(s.result); setTab('overview')
      toast(`Comparando com o scan de ${when(s.created_at)} (tracejado)`)
    } catch (e: any) { toast(e.message, 'bad') }
  }

  async function changeVisibility(id: number, visibility: Visibility) {
    try {
      const m = await api<ScanMeta>(`/api/scans/${id}`, { visibility }, 'PATCH')
      setHist((h) => h && { ...h, items: h.items.map((s) => (s.id === id ? m : s)) })
      if (meta?.id === id) setMeta(m)
      toast(visibility === 'shared' ? 'Compartilhado com quem tem acesso a todos os schemas do scan' : 'Agora só você vê este scan')
    } catch (e: any) { toast(e.message, 'bad') }
  }

  async function deleteSaved(id: number) {
    try {
      await api(`/api/scans/${id}`, undefined, 'DELETE')
      setHist((h) => h && { ...h, items: h.items.filter((s) => s.id !== id) })
      if (meta?.id === id) setMeta(null)
      toast('Scan excluído do histórico')
    } catch (e: any) { toast(e.message, 'bad') }
  }

  function exportJson() {
    if (!scan) return
    const blob = new Blob([JSON.stringify({ ...scan, manual_answers: manual }, null, 2)], { type: 'application/json' })
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob); a.download = `ontology-workbench-${new Date().toISOString().slice(0, 10)}.json`; a.click()
  }

  const goFix = (checkId: string) => { setFixId(checkId); setTab('fix') }
  const goLayer = (l: number) => { setLayer(l); setTab('diag') }

  const applyStep = useCallback((n: number) => {
    const p = PASSOS[n - 1]
    setTab(tabOfStep(n))
    if (p.aba === 'diag') {
      const [l, c] = (p.extra ?? '').split(':')
      setLayer(l ? Number(l) : null); setFocusCheck(c || null)
    }
    if (p.aba === 'fix' && p.extra) setFixId(p.extra)
  }, [])
  const irParaPasso = (n: number) => { setPasso(n); applyStep(n) }
  useEffect(() => { if (INICIO.ativo) applyStep(INICIO.passo) }, [applyStep])
  useEffect(() => gravarRoteiroNaUrl(roteiro ? PASSOS[passo - 1].aba : tab, roteiro, passo), [tab, roteiro, passo])

  // Aberto num passo que precisa de scan (link do catálogo, slide), o roteiro abre o scan salvo mais recente do escopo.
  useEffect(() => {
    if (!roteiro || scan || scanning || PASSOS[passo - 1].aba === 'inicio' || !hist?.items.length || roteiroAbriuScan.current) return
    roteiroAbriuScan.current = true
    const list = schemas.split(/[\n,]/).map((s) => s.trim()).filter(Boolean)
    const saved = hist.items.find((s) => sameScope(s.schemas, list)) ?? hist.items[0]
    openSaved(saved.id).then(() => applyStep(passo))
  }, [roteiro, passo, scan, scanning, hist])
  const historyProps = {
    hist, loading: histLoading, currentId: meta?.id, onOpen: openSaved, onVisibility: changeVisibility,
    onDelete: deleteSaved, onRefresh: loadHistory,
  }

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <DatabricksMark size={22} />
          <span className="brand-sep" />
          <OntologyMark size={26} />
          <div><b>Ontology Workbench</b><small>prontidão para o Genie Ontology</small></div>
        </div>
        <div className="top-right">
          <button className={`btn-roteiro ${roteiro ? 'sel' : ''}`} id="roteiro" title="Demo guiada: o passo, a fala e o que clicar"
            onClick={() => { if (roteiro) { setRoteiro(false); setFocusCheck(null) } else { irParaPasso(1); setRoteiro(true) } }}>
            <Route size={15} /> Roteiro
          </button>
          {scan && <button className="btn btn-glass sm" onClick={exportJson}><Download size={14} /> Exportar JSON</button>}
          {cfg?.user && <span className="user">{cfg.user}</span>}
        </div>
      </header>

      {!scan && (
        <section className="hero">
          <OntologyBackdrop />
          <div className="hero-inner">
            <div className="hero-copy">
              <div className="kicker"><GenieMark size={16} /> Genie Ontology · Genie One</div>
              <h1>O seu domínio está pronto para o <span>Genie Ontology</span>?</h1>
              <p>Nota, diagnóstico e correção nas 6 camadas do guia <i>Operationalizing Genie Ontology in Your Data Stack</i>,
                a partir do que o Unity Catalog, o lineage e o Genie mostram de verdade.</p>
              <div className="layer-pills" data-tour="hero-camadas">{LAYERS.map((l, i) => <span key={l}><b>{i}</b>{l}</span>)}</div>
            </div>
            {scanning ? <ScanProgress startedAt={scanning} /> : (
              <div className="setup-card" data-tour="setup">
                <label>Schemas do domínio <small>catalogo.schema ou catalogo.*, um por linha</small></label>
                <textarea id="schemas" rows={4} value={schemas} onChange={(e) => setSchemas(e.target.value)} />
                <div className="hint">Inclua bronze e silver para medir a exposição da camada bruta.</div>
                <label>Genie Agents do domínio <small>opcional</small></label>
                <input id="spaces" value={spaces} onChange={(e) => setSpaces(e.target.value)} placeholder="01f0…" />
                {cfg?.history && (
                  <label className="share-opt">
                    <input type="checkbox" checked={share} onChange={(e) => setShare(e.target.checked)} />
                    <span>Compartilhar o resultado<small>com quem tem acesso a todos os schemas e Genie Agents do scan</small></span>
                  </label>
                )}
                <button className="btn btn-lava big" id="run" onClick={runScan}><Play size={18} /> Rodar scan</button>
                {err && <div className="err">{err}</div>}
              </div>
            )}
            {cfg?.history && !scanning && (
              <div className="hero-hist"><History compact {...historyProps} /></div>
            )}
          </div>
        </section>
      )}

      {scan && (
        <>
          <div className="scopebar">
            <div className="scope-chips" data-tour="escopo">
              {scan.scope.length > 12 && !allChips
                ? [...new Set(scan.scope.map((s) => s.schema.split('.')[0]))].map((cat) => {
                    const sc = scan.scope.filter((s) => s.schema.split('.')[0] === cat)
                    const raw = sc.filter((s) => (overrides[s.schema] ?? s.kind) === 'bruto').length
                    return (
                      <span key={cat} className="chip k-catalogo" id="scope-summary">
                        {cat} <small>{sc.length} schemas · {sc.length - raw} curados · {raw} brutos</small>
                      </span>
                    )
                  })
                : scan.scope.map((s) => {
                    const kind = overrides[s.schema] ?? s.kind
                    return (
                      <button key={s.schema} className={`chip k-${kind}`} title="Clique para inverter curado/bruto"
                        onClick={() => { setOverrides({ ...overrides, [s.schema]: kind === 'curado' ? 'bruto' : 'curado' }); setDirty(true) }}>
                        {s.schema.split('.')[1]} <small>{kind}</small>
                      </button>
                    )
                  })}
              {scan.scope.length > 12 && (
                <button className="chip-toggle" id="scope-toggle" onClick={() => setAllChips(!allChips)}>
                  {allChips ? 'recolher' : `ver os ${scan.scope.length} schemas`}
                </button>
              )}
              <span className="identity">lido como <b>{scan.identity}</b> · {scan.elapsed_s}s</span>
              {meta && (
                <span className="identity saved" id="saved-info">
                  {fromHistory ? <>scan salvo de <b>{when(meta.created_at)}</b> ({ago(meta.created_at)}){meta.mine ? '' : <> · por <b>{meta.owner}</b></>}</> : 'salvo no histórico'}
                  {' · '}{meta.visibility === 'shared' ? <Users size={12} /> : <Lock size={12} />} {VIS_LABEL[meta.visibility]}
                </span>
              )}
            </div>
            <div className="scope-actions">
              {cfg?.history && (
                <button className="btn btn-glass sm" onClick={() => setTab('hist')}><HistoryIcon size={14} /> Scans anteriores</button>
              )}
              <button className={`btn ${dirty || fromHistory ? 'btn-lava' : 'btn-navy'}`} id="run" data-tour="rodar-de-novo" onClick={runScan} disabled={!!scanning}>
                <RefreshCw size={15} className={scanning ? 'spin' : ''} /> {scanning ? 'Rodando…' : 'Rodar scan de novo'}
              </button>
            </div>
          </div>
          <nav className="tabs" id="tabs">
            {TABS.filter(([id]) => id !== 'hist' || cfg?.history).map(([id, label, Icon]) => (
              <button key={id} className={tab === id ? 'on' : ''} data-tab={id} onClick={() => setTab(id)}>
                {Icon ? <Icon size={16} /> : <GenieMark size={15} />} {label}
              </button>
            ))}
          </nav>
          <main className="content" id="results">
            {fromHistory && meta && tab !== 'hist' && (
              <div className="saved-banner">
                <HistoryIcon size={16} />
                <span>Você está vendo o scan salvo de <b>{when(meta.created_at)}</b> ({ago(meta.created_at)}).
                  Mudanças no catálogo depois disso, inclusive correções aplicadas aqui, só aparecem num scan novo.</span>
                <button className="btn btn-ghost sm" onClick={runScan} disabled={!!scanning}><RefreshCw size={14} /> Rodar agora</button>
              </div>
            )}
            {tab === 'overview' && (
              <div className="overview">
                <div className="ov-top">
                  <div className="card score-card" data-tour="nota">
                    <div className="card-kicker">Nota geral</div>
                    <ScoreRing value={scan.overall} prev={prev?.overall} />
                    <p className="stage">{stageText(scan)}</p>
                  </div>
                  <div className="card stairs-card" data-tour="camadas">
                    <div className="card-kicker">As 6 camadas do guia <small>clique para ver os checks</small></div>
                    <LayerStairs scan={scan} prev={prev} onPick={goLayer} />
                  </div>
                  <div className="card radar-card">
                    <div className="card-kicker">Equilíbrio entre camadas {prev && <small>tracejado: scan anterior</small>}</div>
                    <LayerRadar scan={scan} prev={prev} />
                  </div>
                </div>
                <Inventory scan={scan} />
                {prev && <ScanDiff prev={prev} scan={scan} />}
                <OntologyMap scan={scan} />
              </div>
            )}
            {tab === 'diag' && <Diagnostics scan={scan} layer={layer} setLayer={setLayer} onFix={goFix} focus={roteiro ? focusCheck : null} />}
            {tab === 'val' && cfg && <Validator scan={scan} cfg={cfg} />}
            {tab === 'fix' && <FixStudio scan={scan} checkId={fixId} setCheckId={setFixId} toast={toast} onApplied={() => setDirty(true)} />}
            {tab === 'plan' && <AiPlan scan={scan} manual={manual} />}
            {tab === 'man' && <Checklist items={scan.manual} onChange={setManual} />}
            {tab === 'hist' && <History {...historyProps} onCompare={compareSaved} />}
            {err && <div className="err">{err}</div>}
          </main>
          {scanning && (
            <div className="modal-bg"><ScanProgress startedAt={scanning} /></div>
          )}
        </>
      )}
      <Toasts items={toasts} />
      {roteiro && <Roteiro passos={PASSOS} passo={passo} onPasso={irParaPasso} onSair={() => { setRoteiro(false); setFocusCheck(null) }} />}
    </div>
  )
}
