// Turns the rows of GET /api/models into what the model list shows.

// The part of an id before the slash says who made the model.
const MAKERS = {
  nvidia: 'NVIDIA', meta: 'Meta', openai: 'OpenAI', google: 'Google', microsoft: 'Microsoft',
  mistralai: 'Mistral AI', qwen: 'Qwen', 'deepseek-ai': 'DeepSeek', moonshotai: 'Moonshot AI',
  minimaxai: 'MiniMax', 'z-ai': 'Z.ai', ibm: 'IBM', bytedance: 'ByteDance', 'stepfun-ai': 'StepFun',
}

function titleCase(slug) {
  return slug.split(/[-_]/).filter(Boolean).map(w => w[0].toUpperCase() + w.slice(1)).join(' ')
}

export function makerOf(row) {
  if (row.maker) return row.maker
  const owner = row.id.includes('/') ? row.id.split('/')[0] : ''
  return MAKERS[owner] || titleCase(owner)
}

// "checked today", "checked yesterday" or a date (with the year when it is another one)
export function checkedText(iso, now = new Date()) {
  const d = iso ? new Date(iso) : null
  if (!d || Number.isNaN(d.getTime())) return 'not checked yet'
  const day = x => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime()
  const days = Math.round((day(now) - day(d)) / 86400000)
  if (days === 0) return 'checked today'
  if (days === 1) return 'checked yesterday'
  const opts = { month: 'short', day: 'numeric' }
  if (d.getFullYear() !== now.getFullYear()) opts.year = 'numeric'
  return `checked ${d.toLocaleDateString('en-US', opts)}`
}

// A row without an `online` field comes from a backend that only lists models it can use now.
export function isOnline(row) {
  return row.online !== false
}

const SPEED = { fast: 'Fast', medium: 'Medium speed', slow: 'Slow' }

// Short words about a model. What is not known is left out, never guessed.
function traitsOf(row) {
  return [
    SPEED[row.speed],
    ...(Array.isArray(row.good_at) ? row.good_at : []),
    row.reads_pictures === true && 'reads pictures',
    row.uses_tools === false && "can't look into files or save memory",
  ].filter(Boolean).join(' · ')
}

// One entry per model: two roles can share one id. Online first, then by name.
// The backend leaves out models that do not answer, so the open chat's own model (`keepId`) is
// added when it is missing.
export function toModelCards(rows, labelFor, keepId) {
  if (keepId && !rows.some(r => r?.id === keepId)) rows = [...rows, { id: keepId, online: false, unlisted: true }]
  const byId = new Map()
  for (const row of rows) {
    if (!row?.id || byId.has(row.id)) continue
    byId.set(row.id, {
      id: row.id,
      name: labelFor(row.id),
      maker: makerOf(row),
      online: isOnline(row),
      checked: row.unlisted ? '' : checkedText(isOnline(row) ? row.last_answered_at : row.last_checked_at),
      traits: traitsOf(row),
    })
  }
  return [...byId.values()].sort((a, b) => (b.online - a.online) || a.name.localeCompare(b.name, 'en', { numeric: true }))
}

export function matchesModel(card, text) {
  const needle = text.trim().toLowerCase()
  return !needle || [card.id, card.name, card.maker].some(v => v.toLowerCase().includes(needle))
}

export function dayText(iso) {
  const d = iso ? new Date(iso) : null
  return d && !Number.isNaN(d.getTime()) ? d.toLocaleDateString('en-US', { month: 'short', day: 'numeric' }) : ''
}

// Last and next check in one line.
export function checkLine(check) {
  const last = dayText(check.last_at), next = dayText(check.next_at)
  return [
    check.running ? 'a check is running now' : last ? `last check ${last}` : 'Not checked yet',
    next && `next check ${next}`,
  ].filter(Boolean).join(' · ')
}
