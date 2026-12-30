import { useEffect } from 'react'
import Dialog from '../../ui/Dialog.jsx'
import { usePanelProps } from '../PanelPropsContext.js'
import ActionNote from '../ActionNote'
import AuthImage from '../AuthImage'

const isImageMime = m => m && m.startsWith('image/')
const TABS = { preview: 'Preview', view: 'Text', edit: 'Edit', versions: 'Versions' }

export default function FileViewer() {
  const p = usePanelProps()
  const f = p.files
  const file = f.fileViewer
  const tab = f.viewerTab

  useEffect(() => {
    if (file && isImageMime(file.mime_type) && tab === 'view') f.setViewerTab('preview')
  }, [file?.id])

  if (!file) return null
  const tabs = (isImageMime(file.mime_type) ? ['preview', 'view', 'edit', 'versions'] : ['view', 'edit', 'versions'])
    .filter(t => t !== 'edit' || file.editable !== false)   // Word, Excel, PDF and pictures cannot be edited as text

  function open(t) {
    f.setViewerTab(t)
    if (t === 'edit') f.setViewerEdit(file.content)
    if (t === 'versions' && f.viewerVersions.length === 0) f.loadFileVersions(file.id)
  }

  return (
    <Dialog title={file.filename} size="mid" onClose={() => f.setFileViewer(null)}
      head={<button type="button" className="text" onClick={() => f.downloadFile(file.id, file.filename)}>Download</button>}>
      <div className="pb viewer">
        <div className="seg">
          {tabs.map(t => <button key={t} type="button" aria-pressed={tab === t} onClick={() => open(t)}>{TABS[t]}</button>)}
        </div>
        <ActionNote note={f.fileNote} />
        {tab === 'preview' && <AuthImage token={p.token} src={`/api/files/${file.id}/download`} alt={file.filename} />}
        {tab === 'view' && <pre className="card">{file.content}</pre>}
        {tab === 'edit' && (
          <form onSubmit={e => { e.preventDefault(); f.saveFileEdit(file.id, f.viewerEdit) }}>
            <textarea aria-label="File text" value={f.viewerEdit} onChange={e => f.setViewerEdit(e.target.value)} />
            <div className="row">
              <button className="btn" disabled={f.viewerSaving}>{f.viewerSaving ? 'Saving...' : 'Save'}</button>
              <button type="button" onClick={() => f.setViewerTab('view')}>Cancel</button>
            </div>
          </form>
        )}
        {tab === 'versions' && (
          <div>
            {f.viewerVerLoading && <p className="sm">Loading...</p>}
            {!f.viewerVerLoading && f.viewerVersions.length === 0 && <p>No saved versions yet.</p>}
            {!f.viewerVerLoading && f.viewerVersions.map(v => (
              <div key={v.id}>
                <div className="li">
                  <div className="grow">Version {v.version}<div className="sm">{p.fmtDate(v.created_at)} · {v.size_chars.toLocaleString()} characters</div></div>
                  <button type="button" className="text" onClick={() => f.viewFileVersion(file.id, v.id)}>{f.versionView?.id === v.id ? 'Hide' : 'View'}</button>
                  <button type="button" className="text" onClick={() => f.restoreFileVersion(file.id, v.id)}>Restore</button>
                </div>
                {f.versionView?.id === v.id && <pre className="card">{f.versionView.content}</pre>}
              </div>
            ))}
          </div>
        )}
      </div>
    </Dialog>
  )
}
