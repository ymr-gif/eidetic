// Default-order sort for the catalog list: useful rows first. The catalog holds
// ~67 rows, mostly not_found — plain id-order buries every live/enabled model
// under a wall of dead ones. "Shown" is no group of its own: new models start as shown.
//   0 role model · 1 live and shown · 2 live, hidden · 3 timeout/error (transient) · 4 the rest
// Within a group: latency ascending (null latency sorts last), then id.
const TRANSIENT = new Set(['timeout', 'error'])

function rowRank(row) {
  if (row.is_role_model) return 0
  if (row.status === 'live') return row.enabled ? 1 : 2
  if (TRANSIENT.has(row.status)) return 3
  return 4
}

export function sortCatalogRows(rows) {
  return [...rows].sort((a, b) => {
    const ra = rowRank(a), rb = rowRank(b)
    if (ra !== rb) return ra - rb
    const la = a.latency_ms ?? Infinity, lb = b.latency_ms ?? Infinity
    if (la !== lb) return la - lb
    return a.id < b.id ? -1 : a.id > b.id ? 1 : 0
  })
}

// "last scan" line: relative time (title carries the absolute ISO timestamp),
// trigger, and the useful summary counts. scan_meta is null until the first
// scan ever runs.
function relTime(iso) {
  const diffS = Math.round((Date.now() - new Date(iso).getTime()) / 1000)
  if (diffS < 5) return 'just now'
  if (diffS < 60) return `${diffS}s ago`
  const diffM = Math.round(diffS / 60)
  if (diffM < 60) return `${diffM}m ago`
  const diffH = Math.round(diffM / 60)
  if (diffH < 24) return `${diffH}h ago`
  return `${Math.round(diffH / 24)}d ago`
}

export function describeScan(scanMeta) {
  if (!scanMeta) return { text: 'no check recorded yet', title: '' }
  const { ran_at, trigger, scanned, live } = scanMeta
  const parts = [`last check ${ran_at ? relTime(ran_at) : 'unknown time'}`]
  if (trigger) parts.push(trigger)
  if (scanned != null) parts.push(`${scanned} checked · ${live || 0} live`)
  return {
    text: parts.join(' · '),
    title: ran_at ? new Date(ran_at).toLocaleString() : '',
  }
}

// When the next check is, and the small check of only the models in use.
export function describeNext(nextAt, small) {
  const at = iso => new Date(iso).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })
  const parts = []
  if (nextAt) parts.push(`next check ${at(nextAt)}`)
  if (small?.ran_at) parts.push(`models in use checked ${relTime(small.ran_at)}`)
  if (small?.stopped?.length) parts.push(`stopped answering: ${small.stopped.join(', ')}`)
  return parts.join(' · ')
}
