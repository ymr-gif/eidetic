const HEAD = /^\[([A-Z]+)\]$/

export function groups(text) {
  const out = []
  let cur = null
  for (const raw of (text || '').split('\n')) {
    const line = raw.trim()
    if (!line) continue
    const head = line.match(HEAD)
    if (head) { cur = { name: head[1][0] + head[1].slice(1).toLowerCase(), lines: [] }; out.push(cur); continue }
    if (!cur) { cur = { name: '', lines: [] }; out.push(cur) }
    cur.lines.push(raw)
  }
  return out.filter(g => g.lines.length)
}

export function count(memData) {
  const lines = [...groups(memData?.content), ...groups(memData?.project_summary)].flatMap(g => g.lines)
  return { facts: lines.length, words: lines.join(' ').split(/\s+/).filter(Boolean).length }
}
