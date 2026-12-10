/**
 * Demo guiada: um painel que conduz a apresentação passo a passo e destaca na tela o que
 * está sendo mostrado, para quem apresenta sem ter decorado a demo.
 *
 * O componente não conhece a demo. Cada passo diz em que aba fica e quais elementos
 * destacar, pelo atributo `data-tour` (o primeiro que estiver visível vence). O estado
 * vive na URL (`?roteiro=1&passo=N`): o link abre direto num passo, e o app pode ser
 * embutido num slide já guiando.
 *
 * Teclado: ← e → trocam de passo, Esc sai. O painel se afasta do destaque sozinho e
 * pode ser arrastado; duplo clique na alça o devolve ao lugar automático.
 */
import { ChevronLeft, ChevronRight, Clock, Eye, GripHorizontal, MousePointerClick, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { PointerEvent as ReactPointerEvent } from 'react'

export type Passo = {
  aba: string
  /** Parâmetro extra da aba (ex.: o lote que a rastreabilidade abre). */
  extra?: string
  /** Valores de `data-tour`, em ordem de preferência. */
  alvos: string[]
  /** `leitura`: só olhar e falar. `escrita`: quem apresenta clica em algo. */
  tipo: 'leitura' | 'escrita'
  tempo: string
  titulo: string
  /** O que dizer, entre aspas no painel. */
  fala: string
  /** O clique esperado, nos passos de escrita. */
  acao?: string
  /** Pergunta que o passo deixa digitada no Genie do app. */
  pergunta?: string
}

const MARGEM_DESTAQUE = 8
const MARGEM_PAINEL = 20
const BORDA_TELA = 12

type Caixa = { top: number; left: number; width: number; height: number }
type Ponto = { left: number; top: number }

export function lerRoteiroDaUrl(total: number): { ativo: boolean; passo: number } {
  const q = new URLSearchParams(location.search)
  return { ativo: q.get('roteiro') === '1', passo: Math.min(total, Math.max(1, Number(q.get('passo')) || 1)) }
}

/** Mantém `aba`, `roteiro` e `passo` na URL sem empilhar histórico. */
export function gravarRoteiroNaUrl(aba: string, ativo: boolean, passo: number) {
  const q = new URLSearchParams(location.search)
  q.set('aba', aba)
  if (ativo) { q.set('roteiro', '1'); q.set('passo', String(passo)) } else { q.delete('roteiro'); q.delete('passo') }
  const nova = `${location.pathname}?${q}${location.hash}`
  if (nova !== `${location.pathname}${location.search}${location.hash}`) history.replaceState(null, '', nova)
}

function dentroDaTela(p: Ponto, w: number, h: number): Ponto {
  const maxLeft = Math.max(BORDA_TELA, window.innerWidth - w - BORDA_TELA)
  const maxTop = Math.max(BORDA_TELA, window.innerHeight - h - BORDA_TELA)
  return { left: Math.min(Math.max(p.left, BORDA_TELA), maxLeft), top: Math.min(Math.max(p.top, BORDA_TELA), maxTop) }
}

function sobrepoe(c: Caixa, p: Ponto, w: number, h: number) {
  return c.left < p.left + w && c.left + c.width > p.left && c.top < p.top + h && c.top + c.height > p.top
}

/** Canto inferior esquerdo; se cobrir o destaque, inferior direito; senão, superior direito. */
function lugarAutomatico(destaque: Caixa | null, w: number, h: number): Ponto {
  const vw = window.innerWidth
  const vh = window.innerHeight
  const esquerda = { left: MARGEM_PAINEL, top: vh - h - MARGEM_PAINEL }
  if (!destaque || !sobrepoe(destaque, esquerda, w, h)) return esquerda
  const direita = { left: vw - w - MARGEM_PAINEL, top: vh - h - MARGEM_PAINEL }
  return sobrepoe(destaque, direita, w, h) ? { left: vw - w - MARGEM_PAINEL, top: MARGEM_PAINEL } : direita
}

function ehControle(el: EventTarget | null) {
  return !!(el as HTMLElement | null)?.closest?.('button, a, input, select, textarea, [role="button"]')
}

function ehCampoDeTexto(el: EventTarget | null) {
  const e = el as HTMLElement | null
  return !!e && (e.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(e.tagName))
}

function acharAlvo(alvos: string[]): HTMLElement | null {
  for (const alvo of alvos) {
    const el = document.querySelector<HTMLElement>(`[data-tour="${alvo}"]`)
    if (el?.isConnected) {
      const r = el.getBoundingClientRect()
      if (r.width > 0 && r.height > 0) return el
    }
  }
  return null
}

export function Roteiro({ passos, passo, onPasso, onSair }: {
  passos: Passo[]
  passo: number
  onPasso: (n: number) => void
  onSair: () => void
}) {
  const atual = passos[passo - 1]
  const total = passos.length
  const [destaque, setDestaque] = useState<Caixa | null>(null)
  const [alvoAtivo, setAlvoAtivo] = useState<string | null>(null)
  const alvoRef = useRef<HTMLElement | null>(null)
  const rolouPara = useRef<HTMLElement | null>(null)
  const painel = useRef<HTMLElement>(null)
  const [manual, setManual] = useState<Ponto | null>(null)
  const [arrastando, setArrastando] = useState(false)
  const arraste = useRef<{ id: number; dx: number; dy: number } | null>(null)
  const [tamanho, setTamanho] = useState<{ w: number; h: number } | null>(null)
  const [, redesenhar] = useState(0)

  useEffect(() => {
    const el = painel.current
    if (!el) return
    const medir = () => setTamanho((t) => (t && t.w === el.offsetWidth && t.h === el.offsetHeight ? t : { w: el.offsetWidth, h: el.offsetHeight }))
    medir()
    const obs = new ResizeObserver(medir)
    obs.observe(el)
    const aoRedimensionar = () => redesenhar((n) => n + 1)
    window.addEventListener('resize', aoRedimensionar)
    return () => { obs.disconnect(); window.removeEventListener('resize', aoRedimensionar) }
  }, [])

  // O alvo pode demorar a existir (a aba carrega dados): procura de novo a cada 300 ms.
  useEffect(() => {
    alvoRef.current = null
    rolouPara.current = null
    setDestaque(null)
    setAlvoAtivo(null)
    const procurar = () => {
      const el = acharAlvo(atual.alvos)
      if (el !== alvoRef.current) { alvoRef.current = el; setAlvoAtivo(el?.dataset.tour ?? null) }
      if (el && rolouPara.current !== el) {
        rolouPara.current = el
        const r = el.getBoundingClientRect()
        if (r.top < 0 || r.bottom > window.innerHeight) {
          el.scrollIntoView({ behavior: 'smooth', block: r.height > window.innerHeight * 0.8 ? 'start' : 'center' })
        }
      }
    }
    procurar()
    const t = setInterval(procurar, 300)
    return () => clearInterval(t)
  }, [passo, atual.alvos])

  // O destaque acompanha o alvo quadro a quadro (rolagem, animações, layout mudando).
  useEffect(() => {
    let quadro = 0
    let ultimo = ''
    const seguir = () => {
      const el = alvoRef.current
      if (el?.isConnected) {
        const r = el.getBoundingClientRect()
        const c = { top: r.top - MARGEM_DESTAQUE, left: r.left - MARGEM_DESTAQUE, width: r.width + 2 * MARGEM_DESTAQUE, height: r.height + 2 * MARGEM_DESTAQUE }
        const chave = [c.top, c.left, c.width, c.height].map(Math.round).join('|')
        if (chave !== ultimo) { ultimo = chave; setDestaque(c) }
      } else if (ultimo) { ultimo = ''; setDestaque(null) }
      quadro = requestAnimationFrame(seguir)
    }
    quadro = requestAnimationFrame(seguir)
    return () => cancelAnimationFrame(quadro)
  }, [passo])

  useEffect(() => {
    const tecla = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { e.preventDefault(); onSair(); return }
      if (ehCampoDeTexto(e.target) || e.altKey || e.ctrlKey || e.metaKey) return
      if (e.key === 'ArrowRight' && passo < total) { e.preventDefault(); onPasso(passo + 1) }
      if (e.key === 'ArrowLeft' && passo > 1) { e.preventDefault(); onPasso(passo - 1) }
    }
    window.addEventListener('keydown', tecla)
    return () => window.removeEventListener('keydown', tecla)
  }, [passo, total, onPasso, onSair])

  const pegar = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (e.button !== 0 || ehControle(e.target) || !painel.current) return
    const r = painel.current.getBoundingClientRect()
    arraste.current = { id: e.pointerId, dx: e.clientX - r.left, dy: e.clientY - r.top }
    e.currentTarget.setPointerCapture(e.pointerId)
    setArrastando(true)
    e.preventDefault()
  }
  const mover = (e: ReactPointerEvent<HTMLDivElement>) => {
    const a = arraste.current
    const el = painel.current
    if (a && a.id === e.pointerId && el) setManual(dentroDaTela({ left: e.clientX - a.dx, top: e.clientY - a.dy }, el.offsetWidth, el.offsetHeight))
  }
  const soltar = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (arraste.current?.id !== e.pointerId) return
    arraste.current = null
    setArrastando(false)
    if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId)
  }

  const escrita = atual.tipo === 'escrita'
  const lugar = tamanho ? dentroDaTela(manual ?? lugarAutomatico(destaque, tamanho.w, tamanho.h), tamanho.w, tamanho.h) : null

  return (
    <>
      {destaque && (
        <div className={`rot-spot ${escrita ? 'escrita' : ''}`} data-alvo={alvoAtivo ?? ''} aria-hidden
          style={{ top: destaque.top, left: destaque.left, width: destaque.width, height: destaque.height }} />
      )}
      <aside ref={painel} className={`rot-painel ${arrastando ? 'arrastando' : ''} ${manual ? 'manual' : ''}`} role="dialog" aria-label="Demo guiada"
        data-passo={passo} style={lugar ? { left: lugar.left, top: lugar.top, bottom: 'auto' } : undefined}>
        <div className="rot-arraste" title="Arraste para mover" onPointerDown={pegar} onPointerMove={mover} onPointerUp={soltar} onPointerCancel={soltar}
          onDoubleClick={(e) => { if (!ehControle(e.target)) setManual(null) }}>
          <div className="rot-alca" aria-hidden><GripHorizontal size={14} /></div>
          <div className="rot-topo">
            <span className="rot-num">{passo}<small>/{total}</small></span>
            <span className={`rot-tipo ${escrita ? 'escrita' : ''}`}>
              {escrita ? <><MousePointerClick size={12} /> Escrita · você clica</> : <><Eye size={12} /> Leitura</>}
            </span>
            <span className="rot-tempo"><Clock size={12} /> {atual.tempo}</span>
            <button className="rot-fechar" onClick={onSair} title="Sair da demo guiada (Esc)"><X size={15} /></button>
          </div>
          <h4>{atual.titulo}</h4>
        </div>
        <p className="rot-fala">“{atual.fala}”</p>
        {atual.acao && <p className="rot-acao">{atual.acao}</p>}
        {!destaque && <p className="rot-busca">Procurando o elemento na tela…</p>}
        <div className="rot-pontos">
          {passos.map((p, i) => (
            <button key={i} className={`${i + 1 === passo ? 'sel' : ''} ${p.tipo}`} title={`${i + 1}. ${p.titulo}`} onClick={() => onPasso(i + 1)} />
          ))}
        </div>
        <div className="rot-botoes">
          <button className="btn-fantasma" disabled={passo <= 1} onClick={() => onPasso(passo - 1)}><ChevronLeft size={15} /> Anterior</button>
          <span className="rot-dica">← → · Esc</span>
          {passo < total
            ? <button className="rot-proximo" onClick={() => onPasso(passo + 1)}>Próximo <ChevronRight size={15} /></button>
            : <button className="rot-proximo" onClick={onSair}>Concluir</button>}
        </div>
      </aside>
    </>
  )
}
