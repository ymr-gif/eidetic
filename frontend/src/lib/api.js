// One place that calls the backend and turns any failure into a readable sentence.
// Returns { ok, status, data, error }; it never throws.
export function errorText(status, data) {
  const d = data?.detail ?? data?.error ?? data?.message
  if (typeof d === 'string' && d) return d
  if (Array.isArray(d) && d.length) {
    return d.map(e => {
      const field = Array.isArray(e.loc) ? e.loc.filter(x => x !== 'body').join('.') : ''
      return field ? `${field}: ${e.msg}` : (e.msg || JSON.stringify(e))
    }).join('; ')
  }
  if (d && typeof d === 'object') return d.message || d.msg || JSON.stringify(d)
  return `Request failed (${status})`
}

export async function apiCall(token, method, path, body) {
  const headers = token ? { 'Authorization': `Bearer ${token}` } : {}
  let payload
  if (body instanceof FormData) payload = body
  else if (body !== undefined) {
    headers['Content-Type'] = 'application/json'
    payload = JSON.stringify(body)
  }
  try {
    const r = await fetch(path, { method, headers, body: payload })
    const text = await r.text()
    let data = null
    if (text) { try { data = JSON.parse(text) } catch { data = null } }
    return r.ok
      ? { ok: true, status: r.status, data, error: '' }
      : { ok: false, status: r.status, data, error: errorText(r.status, data) }
  } catch {
    return { ok: false, status: 0, data: null, error: 'Could not reach the server' }
  }
}
