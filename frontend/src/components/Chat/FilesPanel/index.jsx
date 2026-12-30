import Dialog from '../../ui/Dialog.jsx'
import { usePanelProps } from '../PanelPropsContext.js'
import ActionNote from '../ActionNote'
import FileRow from './FileRow.jsx'

export default function FilesPanel() {
  const p = usePanelProps()
  const f = p.files
  if (!f.filesOpen) return null
  const chat = p.conv.activeConvId
  const rows = f.filesTab === 'library' ? f.libFiles : f.attachedFiles

  return (
    <Dialog title="Files" size="mid" onClose={() => f.setFilesOpen(false)}>
      <div className="pb files">
        <div className="seg">
          {['library', 'attached'].map(tab => (
            <button key={tab} type="button" aria-pressed={f.filesTab === tab} onClick={() => f.setFilesTab(tab)}>
              {tab === 'library' ? 'Library' : `In this chat${f.attachedFiles.length ? ` (${f.attachedFiles.length})` : ''}`}
            </button>
          ))}
        </div>
        <div className="row gap">
          <button type="button" className="btn" disabled={f.fileUploading} onClick={() => f.fileInputRef.current?.click()}>
            {f.fileUploading ? 'Uploading...' : 'Upload a file'}
          </button>
          <input ref={f.fileInputRef} type="file" hidden onChange={f.uploadFile} />
        </div>
        <form className="row gap" onSubmit={e => { e.preventDefault(); f.ingestUrl() }}>
          <input type="text" className="grow" aria-label="Web page address" placeholder="https://... add a web page" value={f.urlIngest} onChange={e => f.setUrlIngest(e.target.value)} />
          <button className="line" disabled={f.urlIngesting || !f.urlIngest.trim()}>{f.urlIngesting ? 'Fetching...' : 'Fetch'}</button>
        </form>
        <form className="row gap" onSubmit={e => { e.preventDefault(); f.searchFiles() }}>
          <input type="search" className="grow" aria-label="Search inside files" placeholder="Search inside files" value={f.fileQuery} onChange={e => f.setFileQuery(e.target.value)} />
          <button className="line" disabled={f.fileSearching || !f.fileQuery.trim()}>{f.fileSearching ? 'Searching...' : 'Search'}</button>
          {f.fileHits && <button type="button" onClick={f.clearFileSearch}>Clear</button>}
        </form>
        <ActionNote note={f.fileNote} />
        {f.fileHits && f.fileHits.length === 0 && <p>Nothing found in your files.</p>}
        {f.fileHits?.map((h, i) => (
          <button key={`${h.file_id}-${i}`} type="button" className="mi pick" onClick={() => f.viewFile(h.file_id)}>
            <b>{h.filename}</b><span className="sm block">{(h.chunk || '').slice(0, 200)}</span>
          </button>
        ))}
        {f.filesTab === 'library' && f.libFiles.length > 0 && f.attachedFiles.length === 0 && (
          <p className="sm">To ask about a file, {chat ? '' : 'open a chat, then '}attach it to the chat.</p>
        )}
        {f.filesTab === 'library' && rows.length === 0 && <p>No files yet. Upload a file or add a web page.</p>}
        {f.filesTab === 'attached' && !chat && <p>Open a chat to attach files.</p>}
        {f.filesTab === 'attached' && chat && rows.length === 0 && <p>No files in this chat. Attach one from the library.</p>}
        {(f.filesTab === 'library' || chat) && rows.map(file => <FileRow key={file.id} file={file} library={f.filesTab === 'library'} />)}
      </div>
    </Dialog>
  )
}
