import { useState } from 'react'
import Dialog from '../ui/Dialog.jsx'
import { Item } from '../ui/Popover.jsx'

export function ChatItems({ chat, conv, onRename, close }) {
  const run = f => () => { close(); f() }
  return (
    <>
      <Item onClick={run(() => onRename(chat))}>Rename</Item>
      <Item onClick={run(() => conv.exportConv(chat.id, chat.title, 'markdown'))}>Export as text</Item>
      <Item onClick={run(() => conv.exportConv(chat.id, chat.title, 'json'))}>Export as data</Item>
      <Item onClick={run(() => conv.deleteConv({ stopPropagation() {} }, chat.id))}>Delete</Item>
    </>
  )
}

export function RenameDialog({ chat, conv, onClose }) {
  const [title, setTitle] = useState(chat.title || '')
  function save(e) {
    e.preventDefault()
    const next = title.trim()
    if (!next) return
    onClose()
    if (next !== chat.title) conv.renameConv(chat.id, next)
  }
  return (
    <Dialog title="Rename chat" onClose={onClose}>
      <form className="pb" onSubmit={save}>
        <label className="f"><span>Name</span>
          <input type="text" value={title} onChange={e => setTitle(e.target.value)} autoFocus maxLength={200} />
        </label>
        <div className="row">
          <button type="submit" className="btn" disabled={!title.trim()}>Save</button>
          <button type="button" className="text" onClick={onClose}>Cancel</button>
        </div>
      </form>
    </Dialog>
  )
}
