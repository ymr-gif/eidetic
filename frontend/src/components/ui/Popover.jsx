import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useLayer } from './layers.js'

export default function Popover({ anchor, onClose, label, className = '', alignStart = false, children }) {
  const ref = useRef(null)
  const [pos, setPos] = useState(null)
  useLayer(() => { anchor?.focus(); onClose() })

  useLayoutEffect(() => {
    const el = ref.current
    if (!anchor?.isConnected) { onClose(); return }
    const r = anchor.getBoundingClientRect(), w = el.offsetWidth, h = el.offsetHeight
    const left = Math.max(8, Math.min(alignStart ? r.left : r.right - w, window.innerWidth - w - 8))
    let top = r.bottom + 4
    if (top + h > window.innerHeight - 8) top = Math.max(8, r.top - h - 4)
    setPos(p => p && p.left === left && p.top === top ? p : { left, top })
  })

  useEffect(() => {
    function outside(e) {
      if (ref.current.contains(e.target) || anchor?.contains(e.target)) return
      onClose()
    }
    document.addEventListener('pointerdown', outside, true)
    return () => document.removeEventListener('pointerdown', outside, true)
  }, [anchor, onClose])

  useEffect(() => {
    if (pos && !ref.current.contains(document.activeElement)) ref.current.querySelector('button, input')?.focus({ preventScroll: true })
  }, [!!pos])

  return createPortal(
    <div ref={ref} className={`pop ${className}`} role="dialog" aria-label={label}
      style={pos || { left: 0, top: 0, opacity: 0 }}>
      {children}
    </div>,
    document.body,
  )
}

export function Item({ onClick, children, right, ...rest }) {
  return (
    <button type="button" className="mi" onClick={onClick} {...rest}>
      <span>{children}</span>{right}
    </button>
  )
}
