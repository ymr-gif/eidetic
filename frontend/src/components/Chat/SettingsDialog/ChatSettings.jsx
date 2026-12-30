import { useState } from 'react'
import { ROLE_SUBLABELS } from '../../../lib/chatConstants.js'
import { usePanelProps } from '../PanelPropsContext.js'
import TemplatesPanel from '../TemplatesPanel'

const ROLE_KEYS = ['llama', 'coder', 'reasoning']

export default function ChatSettings({ userRole }) {
  const p = usePanelProps()
  return (
    <>
      {p.conv.activeConvId ? <ChatForm /> : <p>Open a chat first to set its instructions and model.</p>}
      <TemplatesPanel userRole={userRole} />
    </>
  )
}

function ChatForm() {
  const p = usePanelProps()
  const { editSysPrompt, setEditSysPrompt, editLockModel, setEditLockModel, saveSettings, settingsSaving, settingsError, convLockModelAvailable } = p.settings
  const { catalog } = p
  const [find, setFind] = useState('')
  const isRole = editLockModel === '' || ROLE_KEYS.includes(editLockModel)
  const roles = [['', 'Auto'], ...ROLE_KEYS.map(k => [k, (catalog.roleModels?.[k]?.label || k) + (catalog.roleCollides?.[k] ? ` · ${ROLE_SUBLABELS[k]}` : '')])]
  const needle = find.trim().toLowerCase()
  // the three role models as well: a search that skips them looks broken
  const found = needle ? [...(catalog.roleModelList || []), ...(catalog.catalogModels || [])]
    .filter(m => m.id.toLowerCase().includes(needle) || (m.label || '').toLowerCase().includes(needle)).slice(0, 20) : []
  const chosen = isRole ? catalog.roleModels?.[editLockModel]?.label : catalog.labelFor(editLockModel)

  return (
    <form onSubmit={e => { e.preventDefault(); saveSettings() }}>
      <h3>Instructions for this chat</h3>
      <textarea aria-label="Instructions for this chat" rows={5} value={editSysPrompt} onChange={e => setEditSysPrompt(e.target.value)}
        placeholder="You are a helpful assistant specializing in..." />
      <h3>Fixed model</h3>
      {p.conv.convLockModel && convLockModelAvailable === false && <p role="status">The fixed model is unavailable. This chat uses Auto.</p>}
      <div className="seg">
        {roles.map(([key, label]) => (
          <button key={key} type="button" aria-pressed={editLockModel === key} onClick={() => setEditLockModel(key)}>{label}</button>
        ))}
        {!isRole && <button type="button" aria-pressed="true" title="Clear" onClick={() => setEditLockModel('')}>{chosen || editLockModel} (clear)</button>}
      </div>
      <input type="search" aria-label="Search models" placeholder="Search other models" value={find} onChange={e => setFind(e.target.value)}
        onKeyDown={e => { if (e.key === 'Enter') e.preventDefault() }} />
      {needle && found.length === 0 && <p className="sm">No matches.</p>}
      {found.map(m => (
        <button key={m.id} type="button" className="mi pick" onClick={() => { setEditLockModel(m.role || m.id); setFind('') }}>{m.label || m.id}</button>
      ))}
      <p className="sm">{editLockModel ? `All messages in this chat will use ${chosen || editLockModel}.` : 'Auto picks a model for each message.'}</p>
      {settingsError && <p role="status">{settingsError}</p>}
      <button className="btn" disabled={settingsSaving}>{settingsSaving ? 'Saving...' : 'Save'}</button>
    </form>
  )
}
