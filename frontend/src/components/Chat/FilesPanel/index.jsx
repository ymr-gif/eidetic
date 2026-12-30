import s from '../../../lib/chatStyles.js'
import { usePanelProps } from '../PanelPropsContext.js'
import ActionNote from '../ActionNote'
import AuthImage from '../AuthImage'

export default function FilesPanel() {
  const p = usePanelProps()
  const { filesOpen, setFilesOpen, filesTab, setFilesTab, libFiles, attachedFiles, fileUploading, urlIngest, setUrlIngest, urlIngesting, renameId, setRenameId, renameVal, setRenameVal, fileInputRef, attachedIds, uploadFile, ingestUrl, attachFile, detachFile, viewFile, downloadFile, deleteFile, commitRename, statusColor } = p.files
  const { activeConvId } = p.conv
  return (
    <div style={s.filePanel}>
      <div style={s.filePanelHdr}>
        <div style={s.fileTitleRow}>
          <span style={s.fileTitle}>📎 Files & Knowledge</span>
        </div>
      </div>

      <div style={s.tabBar}>
        {['library','attached'].map(tab => (
          <button key={tab} onClick={() => setFilesTab(tab)}
            style={{ ...s.tabBtn, ...(filesTab === tab ? s.tabActive : {}) }}>
            {tab === 'library' ? 'Library' : `Attached${attachedFiles.length ? ` (${attachedFiles.length})` : ''}`}
          </button>
        ))}
      </div>

      <div style={s.fileUploadRow}>
        <button onClick={() => fileInputRef.current?.click()} disabled={fileUploading}
          style={{ ...s.ingestBtn, background:'color-mix(in srgb, var(--quiet) 8%, transparent)', color:'var(--quiet)', borderColor:'color-mix(in srgb, var(--quiet) 40%, transparent)' }}>
          {fileUploading ? 'Uploading…' : '⬆ Upload'}
        </button>
        <input ref={fileInputRef} type="file" style={{ display:'none' }} onChange={uploadFile} />
      </div>

      <div style={s.urlRow}>
        <input value={urlIngest} onChange={e => setUrlIngest(e.target.value)}
          onKeyDown={e => e.key === 'Enter' && ingestUrl()}
          placeholder="https://… ingest URL" style={s.urlInput} />
        <button onClick={ingestUrl} disabled={urlIngesting || !urlIngest.trim()} style={s.ingestBtn}>
          {urlIngesting ? '…' : '⬇ Fetch'}
        </button>
      </div>

      <div style={s.urlRow}>
        <input value={p.files.fileQuery} onChange={e => p.files.setFileQuery(e.target.value)}
          onKeyDown={e => e.key === 'Enter' && p.files.searchFiles()}
          placeholder="Search inside files" style={s.urlInput} />
        <button onClick={p.files.searchFiles} disabled={p.files.fileSearching || !p.files.fileQuery.trim()} style={s.ingestBtn}>
          {p.files.fileSearching ? '…' : 'Search'}
        </button>
        {p.files.fileHits && <button onClick={p.files.clearFileSearch} style={s.ingestBtn}>Clear</button>}
      </div>

      <div style={s.fileList}>
        <ActionNote note={p.files.fileNote} />
        {p.files.fileHits && p.files.fileHits.length === 0 && <p style={s.emptyMem}>Nothing found in your files.</p>}
        {p.files.fileHits && p.files.fileHits.map((h, i) => (
          <div key={`${h.file_id}-${i}`} style={{ ...s.fileItem, cursor:'pointer' }} onClick={() => viewFile(h.file_id)} title="Open file">
            <div style={{ flex:1, minWidth:0 }}>
              <span style={s.fileName}>{h.filename}</span>
              <div style={{ ...s.fileMeta, marginTop:2 }}>{(h.chunk || '').slice(0, 200)}</div>
            </div>
          </div>
        ))}
        {filesTab === 'library' && libFiles.length > 0 && attachedFiles.length === 0 && (
          <p style={s.usageKey}>{activeConvId ? 'To ask about a file, attach it to this chat with +.' : 'To ask about a file, open a chat and attach it with +.'}</p>
        )}
        {filesTab === 'library' && (
          libFiles.length === 0
            ? <p style={s.emptyMem}>No files yet.<br /><span style={{ fontSize:'14px' }}>Upload files or ingest a URL above.</span></p>
            : libFiles.map(f => {
                const sc = statusColor(f.status)
                const isAttached = attachedIds.has(f.id)
                const isImage = f.media_type === 'image'
                return (
                  <div key={f.id} style={s.fileItem}>
                    {isImage && (
                      <AuthImage token={p.token} src={`/api/files/${f.id}/download`} alt="" style={s.imgThumb} />
                    )}
                    <span style={{ ...s.statusBadge, background:sc.bg, color:sc.color }}>{f.status}</span>
                    <div style={{ flex:1, minWidth:0 }}>
                      {renameId === f.id
                        ? <input autoFocus style={s.renameInput} value={renameVal} onChange={e => setRenameVal(e.target.value)}
                            onKeyDown={e => { if (e.key==='Enter') commitRename(f.id); if (e.key==='Escape') setRenameId(null) }}
                            onBlur={() => commitRename(f.id)} />
                        : <span style={s.fileName} title={f.filename}>{f.filename}</span>
                      }
                      {isImage && f.ocr_text && (
                        <div style={{ ...s.fileMeta, marginTop:2, overflow:'hidden', textOverflow:'ellipsis', whiteSpace:'nowrap' }}>{f.ocr_text}</div>
                      )}
                    </div>
                    <button onClick={() => { setRenameId(f.id); setRenameVal(f.filename) }} style={s.attachBtn} title="Rename">✎</button>
                    <button onClick={() => viewFile(f.id)} style={s.attachBtn} title="View contents">👁</button>
                    <button onClick={() => downloadFile(f.id, f.filename)} style={s.attachBtn} title="Download">⬇</button>
                    {activeConvId && (
                      <button onClick={() => isAttached ? detachFile(f.id) : attachFile(f.id)}
                        style={{ ...s.attachBtn, ...(isAttached ? s.attachedBtn : {}) }}
                        title={isAttached ? 'Detach from conversation' : 'Attach to conversation'}>
                        {isAttached ? '✓' : '+'}
                      </button>
                    )}
                    <button onClick={() => deleteFile(f.id)} style={s.delBtn} title="Delete file">🗑</button>
                  </div>
                )
              })
        )}
        {filesTab === 'attached' && (
          !activeConvId
            ? <p style={s.emptyMem}>Open a conversation to attach files.</p>
            : attachedFiles.length === 0
              ? <p style={s.emptyMem}>No files attached.<br /><span style={{ fontSize:'14px' }}>Switch to Library tab to attach files.</span></p>
              : attachedFiles.map(f => {
                  const sc = statusColor(f.status)
                  const isImage = f.media_type === 'image'
                  return (
                    <div key={f.id} style={s.fileItem}>
                      {isImage && (
                        <AuthImage token={p.token} src={`/api/files/${f.id}/download`} alt="" style={s.imgThumb} />
                      )}
                      <span style={{ ...s.statusBadge, background:sc.bg, color:sc.color }}>{f.status}</span>
                      <div style={{ flex:1, minWidth:0 }}>
                        <span style={s.fileName} title={f.filename}>{f.filename}</span>
                        {isImage && f.ocr_text && (
                          <div style={{ ...s.fileMeta, marginTop:2, overflow:'hidden', textOverflow:'ellipsis', whiteSpace:'nowrap' }}>{f.ocr_text}</div>
                        )}
                      </div>
                      <button onClick={() => viewFile(f.id)} style={s.attachBtn} title="View contents">👁</button>
                      <button onClick={() => detachFile(f.id)} style={s.attachBtn} title="Detach">✕</button>
                    </div>
                  )
                })
        )}
      </div>
    </div>
  )
}
