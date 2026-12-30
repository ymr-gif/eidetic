import { useEffect, useRef } from 'react'
import { createPortal } from 'react-dom'
import Icon from './Icon.jsx'
import { useLayer } from './layers.js'

export default function Dialog({ title, onClose, size = '', head, children }) {
  const ref = useRef(null)
  useLayer(onClose)
  useEffect(() => {
    const before = document.activeElement
    if (!ref.current.contains(document.activeElement)) ref.current.focus()
    return () => { if (before?.isConnected) before.focus?.() }
  }, [])
  return createPortal(
    <div className="veil" onMouseDown={e => { if (e.target === e.currentTarget) onClose() }}>
      <div ref={ref} tabIndex={-1} className={`dlg ${size}`} role="dialog" aria-modal="true" aria-label={title}>
        <div className="ph">
          <h2 className="grow">{title}</h2>
          {head}
          <button type="button" className="ib" aria-label="Close" title="Close" onClick={onClose}><Icon name="x" /></button>
        </div>
        {children}
      </div>
    </div>,
    document.body,
  )
}
