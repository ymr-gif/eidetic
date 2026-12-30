export function layout(triples) {
  const near = new Map()
  const link = (a, b) => { if (!near.has(a)) near.set(a, new Set()); near.get(a).add(b) }
  for (const t of triples) { link(t.source, t.target); link(t.target, t.source) }
  const names = [...near.keys()].sort((a, b) => near.get(b).size - near.get(a).size || a.localeCompare(b))
  const depth = new Map(), kids = new Map(), parent = new Map(), roots = []
  for (const root of names) {
    if (depth.has(root)) continue
    roots.push(root); depth.set(root, 0)
    const queue = [root]
    while (queue.length) {
      const n = queue.shift()
      kids.set(n, [])
      if (depth.get(n) >= 3) continue
      for (const k of near.get(n)) {
        if (depth.has(k)) continue
        depth.set(k, depth.get(n) + 1); parent.set(k, n); kids.get(n).push(k); queue.push(k)
      }
    }
  }
  const order = [], place = new Map()
  let row = 1
  function walk(n) {
    const first = row
    order.push(n)
    kids.get(n).forEach(walk)
    if (!kids.get(n).length) row++
    place.set(n, { column: depth.get(n) + 1, row: `${first} / span ${row - first}`, depth: depth.get(n) })
  }
  roots.forEach(walk)
  return { order, place, parent }
}
