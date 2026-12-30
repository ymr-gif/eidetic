import { usePanelProps } from '../PanelPropsContext.js'
import AuthImage from '../AuthImage'

const STATUS = { ready: 'Ready', uploaded: 'Waiting to be read', processing: 'Being read', error: 'Could not be read', failed: 'Could not be read' }

export default function FileRow({ file, library }) {
  const p = usePanelProps()
  const f = p.files
  const chat = p.conv.activeConvId
  const image = file.media_type === 'image'
  const attached = f.attachedIds.has(file.id)
  return (
    <div className="li">
      {image && <AuthImage token={p.token} src={`/api/files/${file.id}/download`} alt="" />}
      <div className="grow">
        {library && f.renameId === file.id
          ? <input type="text" autoFocus aria-label="New file name" value={f.renameVal} onChange={e => f.setRenameVal(e.target.value)}
              onKeyDown={e => {
                if (e.key === 'Enter') f.commitRename(file.id)
                if (e.key === 'Escape') { e.stopPropagation(); f.setRenameId(null) }
              }}
              onBlur={() => f.commitRename(file.id)} />
          : <b>{file.filename}</b>}
        <div className="sm">{STATUS[file.status] || file.status}{image && file.ocr_text ? ` · ${file.ocr_text.slice(0, 80)}` : ''}</div>
      </div>
      <div className="row">
        <button type="button" className="text" onClick={() => f.viewFile(file.id)}>Open</button>
        {library && <>
          <button type="button" className="text" onClick={() => { f.setRenameId(file.id); f.setRenameVal(file.filename) }}>Rename</button>
          <button type="button" className="text" onClick={() => f.downloadFile(file.id, file.filename)}>Download</button>
        </>}
        {chat && <button type="button" className="text" aria-pressed={attached} onClick={() => attached ? f.detachFile(file.id) : f.attachFile(file.id)}>{attached ? 'Remove from chat' : 'Attach'}</button>}
        {library && <button type="button" className="text" onClick={() => f.deleteFile(file.id)}>Delete</button>}
      </div>
    </div>
  )
}
