import { useEffect } from 'react'
import { usePanelProps } from '../PanelPropsContext.js'
import Dialog from '../../ui/Dialog.jsx'

export default function AsText({ onClose }) {
  const { mem } = usePanelProps()
  useEffect(() => { mem.openEdit(); return () => mem.cancelEdit() }, [])

  async function save(e) {
    e.preventDefault()
    if (await mem.saveEdit()) onClose()
  }

  return (
    <Dialog title="Edit memory as text" size="wide" onClose={onClose}>
      <form className="pb" onSubmit={save}>
        <label className="f"><span>About you (one fact per line, [HEADING] starts a group)</span>
          <textarea rows={9} value={mem.editContent} onChange={e => mem.setEditContent(e.target.value)} />
        </label>
        <label className="f"><span>Project notes</span>
          <textarea rows={4} value={mem.editProj} onChange={e => mem.setEditProj(e.target.value)} />
        </label>
        {mem.memNote && !mem.memNote.ok && <p className="sm" role="status">{mem.memNote.text}</p>}
        <div className="row">
          <button type="submit" className="btn" disabled={mem.memSaving}>{mem.memSaving ? 'Saving…' : 'Save'}</button>
          <button type="button" className="text" onClick={onClose}>Cancel</button>
        </div>
      </form>
    </Dialog>
  )
}
