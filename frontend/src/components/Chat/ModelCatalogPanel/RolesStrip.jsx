import { useCallback, useEffect, useState } from 'react'
import s, { AMBER } from '../../../lib/chatStyles.js'
import { apiCall } from '../../../lib/api.js'
import useAction from '../../../hooks/useAction.js'
import ActionNote from '../ActionNote'

// Which model answers for each role, with assign, pin and clear.
// GET /api/admin/models/roles, PATCH /api/admin/models/roles/{role}.
// A backend without these routes answers 404 or 405: then nothing is shown.
// `enabledKey` changes when a model is turned on or off, so the choices follow.
export default function RolesStrip({ token, enabledKey }) {
  const [roles, setRoles] = useState(null)
  const [models, setModels] = useState([])
  const { busy, note, setNote, run } = useAction()

  const load = useCallback(async () => {
    const [res, live] = await Promise.all([
      apiCall(token, 'GET', '/api/admin/models/roles'),
      apiCall(token, 'GET', '/api/models'),
    ])
    if (res.ok) setRoles(res.data?.roles || [])
    else if (res.status !== 404 && res.status !== 405) setNote({ ok: false, text: res.error })
    // The admin route reports what is saved; this one reports what really answers.
    if (live.ok) setModels(live.data?.models || [])
  }, [token, setNote])
  useEffect(() => { load() }, [load, enabledKey])

  async function change(role, body, question, done) {
    if (question && !window.confirm(question)) return
    const res = await run(role, () => apiCall(token, 'PATCH', `/api/admin/models/roles/${encodeURIComponent(role)}`, body), done)
    if (res.ok) load()
  }

  if (!roles) return <ActionNote note={note} />
  const inUse = Object.fromEntries(models.filter(m => m.role).map(m => [m.role, m.effective || m.id]))
  // Two roles can share one model, so list each id once.
  const choices = [...new Map(models.map(m => [m.id, m.label || m.id]))]

  return (
    <div style={{ marginBottom: '0.6rem' }}>
      <div style={s.editLabel}>Roles</div>
      {roles.map(r => {
        const swapped = r.effective !== r.base
        const waiting = inUse[r.role] && inUse[r.role] !== r.effective
        return (
          <div key={r.role} style={s.modelRow}>
            <div style={s.modelIdentity}>
              <span style={s.modelLabelText}>{r.role}{r.pinned ? ' (pinned)' : ''}</span>
              <span style={s.modelIdText}>{r.base}</span>
            </div>
            {swapped && <div style={{ ...s.modelMetaRow, color: AMBER }}>
              Replaced by {r.effective}{r.reason ? `, reason: ${r.reason}` : ''}{r.promoted_at ? `, ${new Date(r.promoted_at).toLocaleString()}` : ''}
            </div>}
            {waiting && <div style={{ ...s.modelMetaRow, color: AMBER }}>
              Saved but not in use: {inUse[r.role]} still answers. Role replacement may be off on the server (MODEL_AUTO_PROMOTE_ENABLED).
            </div>}
            <div style={{ display: 'flex', gap: '0.3rem', flexWrap: 'wrap', marginTop: '0.4rem' }}>
              <select value="" disabled={!!busy} aria-label={`Model for ${r.role}`} style={{ ...s.modelsSelect, maxWidth: '100%' }}
                onChange={e => change(r.role, { model_id: e.target.value }, `Use ${e.target.value} for ${r.role}, for every user? It stays until you clear it.`, `${r.role}: model saved`)}>
                <option value="">Assign a model</option>
                {choices.filter(([id]) => id !== r.effective).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
              </select>
              <button disabled={!!busy} style={s.actionBtn} title="A pinned role is never replaced automatically"
                onClick={() => change(r.role, { pinned: !r.pinned }, '', r.pinned ? `${r.role}: unpinned` : `${r.role}: pinned`)}>{r.pinned ? 'Unpin' : 'Pin'}</button>
              {(swapped || r.reason) && <button disabled={!!busy} style={s.actionBtn}
                onClick={() => change(r.role, { model_id: null }, `Put ${r.role} back to ${r.base}?`, `${r.role}: back to its own model`)}>Clear</button>}
            </div>
          </div>
        )
      })}
      <ActionNote note={note} />
    </div>
  )
}
