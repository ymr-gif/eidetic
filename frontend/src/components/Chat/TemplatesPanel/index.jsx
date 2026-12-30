import { useEffect, useState } from 'react'
import s, { FG1, FG4, LINE } from '../../../lib/chatStyles.js'
import { apiCall } from '../../../lib/api.js'
import useAction from '../../../hooks/useAction.js'
import { usePanelProps } from '../PanelPropsContext.js'
import ActionNote from '../ActionNote'

const input = { ...s.sideSearchInput, width: '100%', padding: '0.4rem 0.6rem', fontSize:'14px', boxSizing: 'border-box' }

// Unseen characters and long gaps could hide instructions, so spell them out.
const showHidden = text => (text || '').replace(/[\p{Cc}\p{Cf}\p{Co}\p{Cn}\p{Zl}\p{Zp}\u034F\u115F\u1160\u3164\uFFA0\uFE00-\uFE0F\u{E0100}-\u{E01EF}]/gu,
  c => c === '\n' || c === '\t' ? c : `[U+${c.codePointAt(0).toString(16).toUpperCase().padStart(4, '0')}]`)
  .replace(/(?:\n[^\S\n]*){4,}/g, m => `\n[${m.split('\n').length - 2} empty lines]\n`)
  .replace(/[^\S\n]{9,}/g, m => `[${m.length} spaces]`)

export default function TemplatesPanel({ userRole }) {
  const { token, conv } = usePanelProps()
  const [rows, setRows] = useState(null)
  const [form, setForm] = useState(null) // { id?, name, description, content, is_shared }
  const [review, setReview] = useState(null) // another user's template, read again before use
  const { busy, note, setNote, run } = useAction()

  async function load() {
    const res = await apiCall(token, 'GET', '/api/templates')
    if (res.ok) setRows(res.data || [])
    else setNote({ ok: false, text: res.error })
  }
  useEffect(() => { load() }, [])

  async function save() {
    const body = { name: form.name.trim(), description: form.description.trim() || null, content: form.content, is_shared: form.is_shared }
    const res = await run('save', () => form.id
      ? apiCall(token, 'PUT', `/api/templates/${form.id}`, body)
      : apiCall(token, 'POST', '/api/templates', body), 'Template saved')
    if (res.ok) { setForm(null); load() }
  }
  async function remove(t) {
    if (!window.confirm(`Delete the template "${t.name}"?`)) return
    const res = await run('del', () => apiCall(token, 'DELETE', `/api/templates/${t.id}`), 'Template deleted')
    if (res.ok) load()
  }
  // Someone else's text will steer this chat, so show all of it first.
  async function use(t) {
    if (t.is_owner) return apply(t)
    const res = await run('review', () => apiCall(token, 'GET', `/api/templates/${t.id}`))
    if (res.ok) setReview(res.data)
  }
  async function apply(t) {
    const id = conv.activeConvId
    const row = conv.conversations.find(c => c.id === id)
    if (row?.system_prompt?.trim() && !window.confirm('Replace the instructions this chat already has?')) return
    // For someone else's template, save the exact text that was shown: the author may have changed it since.
    const res = await run('apply', () => t.is_owner
      ? apiCall(token, 'POST', `/api/templates/${t.id}/apply/${id}`)
      : apiCall(token, 'PATCH', `/api/conversations/${id}`, { system_prompt: t.content }), `"${t.name}" now guides this chat`)
    if (res.ok) setReview(null)
    if (res.ok) conv.setConversations(prev => prev.map(c => c.id === id ? { ...c, system_prompt: t.content } : c))
  }

  return (
    <div style={s.toolLogPanel}>
      <div style={s.toolLogHdr}>
        <span style={s.toolLogTitle}>Templates</span>
        <div style={{ display: 'flex', gap: '0.4rem', alignItems: 'center' }}>
          <button onClick={() => { setNote(null); setForm({ name: '', description: '', content: '', is_shared: false }) }} style={s.actionBtn}>+ New</button>
          <button onClick={load} style={s.refreshBtn}>Refresh</button>
        </div>
      </div>

      {form && (
        <div style={{ position: 'absolute', inset: 0, background: 'var(--panel-2)', zIndex: 2, display: 'flex', flexDirection: 'column' }}>
          <div style={s.toolLogHdr}>
            <span style={s.toolLogTitle}>{form.id ? 'Edit template' : 'New template'}</span>
            <button onClick={() => setForm(null)} style={s.closeBtn}>Cancel</button>
          </div>
          <div style={{ flex: 1, overflowY: 'auto', padding: '1rem 1.25rem', display: 'flex', flexDirection: 'column', gap: '0.75rem' }}>
            <div>
              <div style={s.editLabel}>Name</div>
              <input aria-label="Name" value={form.name} maxLength={100} onChange={e => setForm({ ...form, name: e.target.value })} style={input} />
            </div>
            <div>
              <div style={s.editLabel}>Description (optional)</div>
              <input aria-label="Description (optional)" value={form.description} onChange={e => setForm({ ...form, description: e.target.value })} style={input} />
            </div>
            <div>
              <div style={s.editLabel}>Instructions for the chat</div>
              <textarea aria-label="Instructions for the chat" value={form.content} onChange={e => setForm({ ...form, content: e.target.value })} rows={8} style={{ ...s.editArea, minHeight: '140px' }} />
            </div>
            {userRole !== 'demo' && <label style={{ ...s.usageKey, display: 'flex', gap: '0.5rem', alignItems: 'center' }}>
              <input type="checkbox" checked={form.is_shared} onChange={e => setForm({ ...form, is_shared: e.target.checked })} />
              Share with every user
            </label>}
            <ActionNote note={note} />
          </div>
          <div style={{ padding: '0.75rem 1.25rem', borderTop: `1px solid ${LINE}`, display: 'flex', gap: '0.5rem', justifyContent: 'flex-end' }}>
            <button onClick={() => setForm(null)} style={s.cancelBtn}>Cancel</button>
            <button onClick={save} disabled={!!busy || !form.name.trim() || !form.content.trim()} style={s.saveBtn}>{busy === 'save' ? 'Saving…' : 'Save'}</button>
          </div>
        </div>
      )}

      <div style={s.toolLogBody}>
        <ActionNote note={note} />
        {!conv.activeConvId && <p style={s.usageKey}>Open a chat to use a template in it.</p>}
        {rows === null && !note && <p style={s.emptyMem}>Loading…</p>}
        {rows?.length === 0 && <p style={s.emptyMem}>No templates yet.</p>}
        {rows?.map(t => (
          <div key={t.id} style={{ ...s.toolLogRow, marginBottom: '8px' }}>
            <div style={{ color: FG1, fontSize: '15px', fontWeight: 700 }}>{t.name}</div>
            <div style={{ color: FG4, fontSize:'14px' }}>{t.is_owner ? 'Yours' : 'From another user'}{t.is_shared ? ' · shared' : ''}</div>
            {t.description && <div style={{ color: FG4, fontSize:'14px' }}>{t.description}</div>}
            <div style={{ display: 'flex', gap: '0.3rem', marginTop: '0.4rem' }}>
              <button onClick={() => use(t)} disabled={!conv.activeConvId || !!busy} style={s.actionBtn}>Use in this chat</button>
              <div style={{ flex: 1 }} />
              {t.is_owner && <button onClick={() => { setNote(null); setForm({ id: t.id, name: t.name, description: t.description || '', content: t.content, is_shared: t.is_shared }) }} style={s.actionBtn}>Edit</button>}
              {(t.is_owner || userRole === 'admin') && <button onClick={() => remove(t)} disabled={!!busy} style={s.delBtn}>Delete</button>}
            </div>
            {review?.id === t.id && (
              <div style={{ marginTop: '0.5rem' }}>
                <div style={s.usageKey}>Written by another user (account {review.user_id}). It will guide every answer in this chat. Read all {review.content.length} characters first:</div>
                <pre style={{ color: FG1, fontSize:'14px', whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', maxHeight: '240px', overflowY: 'auto', border: `1px solid ${LINE}`, padding: '0.5rem' }}>{showHidden(review.content)}</pre>
                <div style={{ display: 'flex', gap: '0.3rem' }}>
                  <button onClick={() => apply(review)} disabled={!conv.activeConvId || !!busy} style={s.actionBtn}>Use these instructions</button>
                  <button onClick={() => setReview(null)} style={s.cancelBtn}>Cancel</button>
                </div>
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  )
}
