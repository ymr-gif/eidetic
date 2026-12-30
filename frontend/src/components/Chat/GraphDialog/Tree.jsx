import { useLayoutEffect, useMemo, useRef, useState } from 'react'
import { layout } from './layout.js'

export default function Tree({ triples, selected, onSelect }) {
  const box = useRef(null)
  const nodes = useRef(new Map())
  const [paths, setPaths] = useState([])
  const [size, setSize] = useState(0)
  const { order, place, parent } = useMemo(() => layout(triples), [triples])

  useLayoutEffect(() => {
    const watch = new ResizeObserver(() => setSize(box.current.offsetWidth * 10000 + box.current.offsetHeight))
    watch.observe(box.current)
    return () => watch.disconnect()
  }, [])

  useLayoutEffect(() => {
    const edges = new Map()
    for (const [kid, up] of parent) edges.set(`${up}\n${kid}`, [up, kid, false])
    if (selected) for (const t of triples) {
      if (t.source !== selected && t.target !== selected) continue
      const tree = [`${t.source}\n${t.target}`, `${t.target}\n${t.source}`].find(k => edges.has(k))
      if (tree) edges.get(tree)[2] = true
      else edges.set(`${t.source}\n${t.target}`, [t.source, t.target, true])
    }
    setPaths([...edges].flatMap(([key, [from, to, on]]) => {
      let a = nodes.current.get(from), b = nodes.current.get(to)
      if (!a || !b) return []
      if (b.offsetLeft < a.offsetLeft) [a, b] = [b, a]
      const wide = b.offsetLeft > a.offsetLeft + a.offsetWidth
      const y1 = a.offsetTop + a.offsetHeight / 2, y2 = b.offsetTop + b.offsetHeight / 2
      const x1 = wide ? a.offsetLeft + a.offsetWidth : a.offsetLeft + 6, x2 = b.offsetLeft
      const d = wide ? `M${x1} ${y1}C${(x1 + x2) / 2} ${y1} ${(x1 + x2) / 2} ${y2} ${x2} ${y2}` : `M${x1} ${y1}V${y2}H${x2}`
      return [{ key, d, on }]
    }))
  }, [size, order, selected])

  return (
    <div className="gbox">
      <div className="gwrap" ref={box}>
        <svg className="wire" aria-hidden="true">
          {[...paths].sort((a, b) => a.on - b.on).map(p => <path key={p.key} d={p.d} fill="none" className={p.on ? 'on' : ''} />)}
        </svg>
        {order.map(n => {
          const at = place.get(n)
          return (
            <button key={n} type="button" className="gn" aria-pressed={selected === n}
              ref={el => { if (el) nodes.current.set(n, el); else nodes.current.delete(n) }}
              style={{ gridColumn: at.column, gridRow: at.row, '--depth': at.depth }}
              onClick={() => onSelect(selected === n ? null : n)}>
              <b className="wrap">{n}</b>
            </button>
          )
        })}
      </div>
    </div>
  )
}
