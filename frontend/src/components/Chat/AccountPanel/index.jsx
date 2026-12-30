import { useEffect, useState } from 'react'
import s from '../../../lib/chatStyles.js'
import { apiCall } from '../../../lib/api.js'
import useAction from '../../../hooks/useAction.js'
import { usePanelProps } from '../PanelPropsContext.js'
import ActionNote from '../ActionNote'

const input = { ...s.sideSearchInput, width: '100%', padding: '0.4rem 0.6rem', fontSize:'14px', boxSizing: 'border-box' }
const section = { marginBottom: '1.25rem' }
const buttons = { display: 'flex', gap: '0.4rem', flexWrap: 'wrap', marginTop: '0.5rem' }

function Secret({ value }) {
  const [copied, setCopied] = useState(false)
  if (!value) return null
  async function copy() {
    try { await navigator.clipboard.writeText(value); setCopied(true); setTimeout(() => setCopied(false), 2000) } catch { /* text stays selectable */ }
  }
  return (
    <div style={{ ...s.tokenBox, marginTop: '0.5rem' }}>
      <span style={{ ...s.tokenText, wordBreak: 'break-all' }}>{value}</span>
      <button onClick={copy} style={s.actionBtn}>{copied ? 'Copied' : 'Copy'}</button>
    </div>
  )
}

export default function AccountPanel() {
  const { token } = usePanelProps()
  const [me, setMe] = useState(null)
  const [newKey, setNewKey] = useState('')
  const [email, setEmail] = useState('')
  const [hook, setHook] = useState(null)
  const keyAct = useAction(), emailAct = useAction(), hookAct = useAction()

  async function loadMe() {
    const res = await apiCall(token, 'GET', '/api/auth/me')
    if (res.ok) { setMe(res.data); setEmail(prev => prev || res.data.email || '') }
    else keyAct.setNote({ ok: false, text: res.error })
  }
  async function loadHook() {
    const res = await apiCall(token, 'GET', '/api/auth/me/webhook-token')
    if (res.ok) setHook(res.data.webhook_token)
    else hookAct.setNote({ ok: false, text: res.error })
  }
  useEffect(() => { loadMe(); loadHook() }, [])

  async function createKey() {
    if (me?.has_api_key && !window.confirm('Create a new API key? The current key stops working.')) return
    const res = await keyAct.run('create', () => apiCall(token, 'POST', '/api/auth/me/api-key'), 'Key created. Copy it now, it is shown once.')
    if (res.ok) { setNewKey(res.data.api_key); loadMe() }
  }
  async function revokeKey() {
    if (!window.confirm('Revoke your API key? Programs using it stop working.')) return
    const res = await keyAct.run('revoke', () => apiCall(token, 'DELETE', '/api/auth/me/api-key'), 'Key revoked')
    if (res.ok) { setNewKey(''); loadMe() }
  }
  async function saveEmail() {
    await emailAct.run('save', () => apiCall(token, 'PATCH', '/api/auth/me/email', { email: email.trim() }), 'Email saved')
  }
  async function clearEmail() {
    if (!window.confirm('Remove the email from your account?')) return
    const res = await emailAct.run('clear', () => apiCall(token, 'PATCH', '/api/auth/me/email', { email: null }), 'Email removed')
    if (res.ok) setEmail('')
  }
  async function createHook() {
    if (hook && !window.confirm('Create a new webhook address? The current one stops working.')) return
    const res = await hookAct.run('create', () => apiCall(token, 'POST', '/api/auth/me/webhook-token'), 'Webhook address created')
    if (res.ok) setHook(res.data.webhook_token)
  }
  async function removeHook() {
    if (!window.confirm('Delete your webhook address? Services using it stop working.')) return
    const res = await hookAct.run('remove', () => apiCall(token, 'DELETE', '/api/auth/me/webhook-token'), 'Webhook address deleted')
    if (res.ok) setHook(null)
  }

  return (
    <div style={s.toolLogPanel}>
      <div style={s.toolLogHdr}><span style={s.toolLogTitle}>Account</span></div>
      <div style={s.toolLogBody}>
        <div style={section}>
          <div style={s.editLabel}>Signed in as</div>
          <div style={s.usageVal}>{me ? `${me.username} (${me.role})` : '…'}</div>
        </div>

        <div style={section}>
          <div style={s.editLabel}>API key</div>
          <div style={s.usageKey}>{me ? (me.has_api_key ? 'You have a key' : 'No key yet') : '…'}</div>
          <Secret value={newKey} />
          <div style={buttons}>
            <button onClick={createKey} disabled={!!keyAct.busy} style={s.actionBtn}>{keyAct.busy === 'create' ? 'Creating…' : 'Create API key'}</button>
            {me?.has_api_key && <button onClick={revokeKey} disabled={!!keyAct.busy} style={s.delBtn}>{keyAct.busy === 'revoke' ? 'Revoking…' : 'Revoke API key'}</button>}
          </div>
          <ActionNote note={keyAct.note} />
        </div>

        <div style={section}>
          <div style={s.editLabel}>Email</div>
          <input type="email" aria-label="Email" value={email} onChange={e => setEmail(e.target.value)} placeholder="you@example.com" style={input} />
          <div style={buttons}>
            <button onClick={saveEmail} disabled={!!emailAct.busy || !email.trim()} style={s.actionBtn}>{emailAct.busy === 'save' ? 'Saving…' : 'Save email'}</button>
            <button onClick={clearEmail} disabled={!!emailAct.busy} style={s.delBtn}>Remove email</button>
          </div>
          <ActionNote note={emailAct.note} />
        </div>

        <div style={section}>
          <div style={s.editLabel}>Webhook address</div>
          {hook
            ? <Secret value={`${window.location.origin}/api/api/webhooks/${hook}`} />
            : <div style={s.usageKey}>None. Create one so another service can send events here.</div>}
          <div style={buttons}>
            <button onClick={createHook} disabled={!!hookAct.busy} style={s.actionBtn}>{hookAct.busy === 'create' ? 'Creating…' : 'Create webhook address'}</button>
            {hook && <button onClick={removeHook} disabled={!!hookAct.busy} style={s.delBtn}>Delete webhook address</button>}
          </div>
          <ActionNote note={hookAct.note} />
        </div>
      </div>
    </div>
  )
}
