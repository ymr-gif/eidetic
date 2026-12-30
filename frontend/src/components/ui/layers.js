import { useEffect, useRef } from 'react'

const stack = []

window.addEventListener('keydown', e => {
  if (e.key !== 'Escape' || !stack.length) return
  e.preventDefault()
  e.stopPropagation()
  stack[stack.length - 1]()
}, true)

export function useLayer(onClose, active = true) {
  const latest = useRef(onClose)
  latest.current = onClose
  useEffect(() => {
    if (!active) return
    const close = () => latest.current()
    stack.push(close)
    return () => { const i = stack.indexOf(close); if (i >= 0) stack.splice(i, 1) }
  }, [active])
}
