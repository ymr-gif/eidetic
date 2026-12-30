import { useState, useRef, useEffect, useCallback, useMemo } from 'react'
import { apiCall, errorText } from '../lib/api.js'

export default function useFiles(token, activeConvId) {
  const [fileQuery, setFileQuery] = useState('')
  const [fileHits, setFileHits] = useState(null)
  const [fileSearching, setFileSearching] = useState(false)
  const [filesOpen, setFilesOpen] = useState(false)
  const [filesTab, setFilesTab] = useState('library')
  const [fileViewer, setFileViewer] = useState(null)
  const [libFiles, setLibFiles] = useState([])
  const [attachedFiles, setAttachedFiles] = useState([])
  const [fileUploading, setFileUploading] = useState(false)
  const [urlIngest, setUrlIngest] = useState('')
  const [urlIngesting, setUrlIngesting] = useState(false)
  const [renameId, setRenameId] = useState(null)
  const [renameVal, setRenameVal] = useState('')
  const [viewerTab, setViewerTab] = useState('view')
  const [viewerEdit, setViewerEdit] = useState('')
  const [viewerSaving, setViewerSaving] = useState(false)
  const [viewerVersions, setViewerVersions] = useState([])
  const [viewerVerLoading, setViewerVerLoading] = useState(false)
  const [versionView, setVersionView] = useState(null)
  const fileInputRef = useRef(null)
  const statusStreamsRef = useRef({})

  // result line for the files panel and for the open file window
  const [fileNote, setFileNote] = useState(null)

  const authHeaders = { 'Authorization': `Bearer ${token}` }
  const say = (ok, text) => setFileNote({ ok, text })

  const loadLibFiles = useCallback(async () => {
    try {
      const r = await fetch('/api/files', { headers: authHeaders })
      if (r.ok) setLibFiles(await r.json())
    } catch { /* ignore */ }
  }, [token])

  const loadAttachedFiles = useCallback(async () => {
    if (!activeConvId) { setAttachedFiles([]); return }
    try {
      const r = await fetch(`/api/conversations/${activeConvId}/files`, { headers: authHeaders })
      if (r.ok) setAttachedFiles(await r.json())
    } catch { /* ignore */ }
  }, [token, activeConvId])

  useEffect(() => {
    if (!filesOpen) return
    loadLibFiles(); loadAttachedFiles()
  }, [filesOpen])

  // load the library once on mount — the provenance trace resolves file
  // source_ids to filenames and must not wait for the Files pane to open
  useEffect(() => { loadLibFiles() }, [])

  useEffect(() => { loadAttachedFiles() }, [activeConvId])

  async function uploadFile(e) {
    const file = e.target.files?.[0]; if (!file) return
    setFileUploading(true); setFileNote(null)
    const fd = new FormData(); fd.append('file', file)
    const r = await apiCall(token, 'POST', '/api/files/upload', fd)
    if (r.ok) { say(true, `Uploaded ${file.name}`); await loadLibFiles() }
    else say(false, `Upload failed: ${r.error}`)
    setFileUploading(false); e.target.value = ''
  }

  async function ingestUrl() {
    const url = urlIngest.trim(); if (!url) return
    setUrlIngesting(true); setFileNote(null)
    const r = await apiCall(token, 'POST', '/api/files/ingest-url', { url })
    if (r.ok) { setUrlIngest(''); say(true, 'Page saved to the library'); await loadLibFiles() }
    else say(false, `Fetch failed: ${r.error}`)
    setUrlIngesting(false)
  }

  async function attachFile(fileId) {
    if (!activeConvId) return
    setFileNote(null)
    const r = await apiCall(token, 'POST', `/api/conversations/${activeConvId}/files`, { file_id: fileId })
    if (!r.ok) say(false, `Not attached: ${r.error}`)
    await loadAttachedFiles()
  }

  async function detachFile(fileId) {
    if (!activeConvId) return
    setFileNote(null)
    const r = await apiCall(token, 'DELETE', `/api/conversations/${activeConvId}/files/${fileId}`)
    if (!r.ok) say(false, `Not detached: ${r.error}`)
    await loadAttachedFiles()
  }

  async function deleteFile(fileId) {
    if (!window.confirm('Delete this file?')) return
    setFileNote(null)
    const r = await apiCall(token, 'DELETE', `/api/files/${fileId}`)
    if (!r.ok) { say(false, `Not deleted: ${r.error}`); return }
    say(true, 'File deleted')
    setAttachedFiles(prev => prev.filter(f => f.id !== fileId))
    await loadLibFiles()
  }

  async function viewFile(fileId) {
    setFileNote(null)
    const r = await apiCall(token, 'GET', `/api/files/${fileId}/content`)
    if (r.ok) { setFileViewer({ ...r.data, id: fileId }); setViewerTab('view'); setViewerVersions([]); setVersionView(null) }
    else say(false, `Could not open the file: ${r.error}`)
    return r
  }

  async function downloadFile(fileId, filename) {
    try {
      const r = await fetch(`/api/files/${fileId}/download`, { headers: authHeaders })
      if (!r.ok) { say(false, `Download failed: ${errorText(r.status, await r.json().catch(() => null))}`); return }
      const blob = await r.blob()
      const url  = URL.createObjectURL(blob)
      const a    = document.createElement('a')
      a.href = url; a.download = filename; a.click()
      URL.revokeObjectURL(url)
    } catch { say(false, 'Download failed: could not reach the server') }
  }

  async function saveFileEdit(fileId, content) {
    setViewerSaving(true); setFileNote(null)
    const r = await apiCall(token, 'PUT', `/api/files/${fileId}/content`, { content })
    if (r.ok) {
      setFileViewer(prev => prev && ({ ...prev, content }))
      setViewerTab('view'); setViewerVersions([])
      say(true, 'Saved')
      await loadLibFiles()
    } else say(false, `Not saved: ${r.error}`)
    setViewerSaving(false)
  }

  async function loadFileVersions(fileId) {
    setViewerVerLoading(true); setVersionView(null)
    const r = await apiCall(token, 'GET', `/api/files/${fileId}/versions`)
    if (r.ok) setViewerVersions(r.data); else say(false, r.error)
    setViewerVerLoading(false)
  }

  // show or hide the text of one old version
  async function viewFileVersion(fileId, versionId) {
    if (versionView?.id === versionId) { setVersionView(null); return }
    setFileNote(null)
    const r = await apiCall(token, 'GET', `/api/files/${fileId}/versions/${versionId}`)
    if (r.ok) setVersionView({ id: versionId, content: r.data.content })
    else say(false, `Could not open the version: ${r.error}`)
  }

  async function restoreFileVersion(fileId, versionId) {
    if (!window.confirm('Restore this version? It replaces the current text.')) return
    setFileNote(null)
    const r = await apiCall(token, 'POST', `/api/files/${fileId}/versions/${versionId}/restore`)
    if (!r.ok) { say(false, `Not restored: ${r.error}`); return }
    const cur = await apiCall(token, 'GET', `/api/files/${fileId}/content`)
    if (cur.ok) setFileViewer(prev => prev && ({ ...prev, content: cur.data.content }))
    setViewerTab('view')
    say(true, 'Version restored')
    await loadFileVersions(fileId)
  }

  async function commitRename(fileId) {
    const name = renameVal.trim(); if (!name) { setRenameId(null); return }
    if (renameId !== fileId) return   // Enter already saved it; the blur that follows is not a second save
    setRenameId(null); setFileNote(null)
    if (libFiles.find(f => f.id === fileId)?.filename === name) return
    const r = await apiCall(token, 'PATCH', `/api/files/${fileId}/rename`, { filename: name })
    if (!r.ok) say(false, `Not renamed: ${r.error}`)
    await loadLibFiles(); await loadAttachedFiles()
  }

  function startStatusStream(fileId) {
    if (statusStreamsRef.current[fileId]) return
    const ctrl = new AbortController()
    statusStreamsRef.current[fileId] = ctrl
    ;(async () => {
      try {
        const res = await fetch(`/api/files/${fileId}/status/stream`, { headers: authHeaders, signal: ctrl.signal })
        if (!res.ok) return
        const reader = res.body.getReader()
        const dec = new TextDecoder()
        let buf = ''
        while (true) {
          const { done, value } = await reader.read()
          if (done) break
          buf += dec.decode(value, { stream: true })
          const lines = buf.split('\n'); buf = lines.pop()
          for (const line of lines) {
            if (!line.startsWith('data: ')) continue
            try {
              const { id, status } = JSON.parse(line.slice(6))
              setLibFiles(prev => prev.map(f => f.id === id ? { ...f, status } : f))
            } catch { /* ignore malformed */ }
          }
        }
      } catch { /* aborted or network error */ } finally {
        delete statusStreamsRef.current[fileId]
      }
    })()
  }

  useEffect(() => {
    if (!filesOpen) {
      Object.values(statusStreamsRef.current).forEach(ctrl => ctrl.abort())
      statusStreamsRef.current = {}
      return
    }
    libFiles.filter(f => f.status === 'uploaded' || f.status === 'processing').forEach(f => startStatusStream(f.id))
  }, [filesOpen, libFiles])

  const attachedIds = useMemo(() => new Set(attachedFiles.map(f => f.id)), [attachedFiles])

  function statusColor(s) {
    if (s === 'ready')      return { bg:'rgba(85,214,124,0.15)', color:'#55d67c' }
    if (s === 'processing' || s === 'uploaded') return { bg:'rgba(242,163,60,0.15)',  color:'#f2a33c' }
    if (s === 'error' || s === 'failed') return { bg:'rgba(229,83,75,0.15)', color:'#e5534b' }
    return { bg:'rgba(139,163,189,0.15)', color:'#8ba3bd' }
  }

  // searches the text inside every file the user owns
  async function searchFiles() {
    const q = fileQuery.trim()
    if (!q) { setFileHits(null); return }
    setFileSearching(true); setFileNote(null)
    const res = await apiCall(token, 'GET', `/api/files/search?${new URLSearchParams({ q, top_k: '10' })}`)
    if (res.ok) setFileHits(res.data || [])
    else { setFileHits(null); setFileNote({ ok: false, text: res.error }) }
    setFileSearching(false)
  }
  function clearFileSearch() { setFileQuery(''); setFileHits(null) }

  return {
    fileQuery, setFileQuery, fileHits, fileSearching, searchFiles, clearFileSearch,
    filesOpen, setFilesOpen,
    filesTab, setFilesTab,
    fileViewer, setFileViewer,
    libFiles,
    attachedFiles, setAttachedFiles,
    fileUploading,
    urlIngest, setUrlIngest,
    urlIngesting,
    renameId, setRenameId,
    renameVal, setRenameVal,
    viewerTab, setViewerTab,
    viewerEdit, setViewerEdit,
    viewerSaving,
    viewerVersions,
    viewerVerLoading,
    versionView, viewFileVersion,
    fileNote, setFileNote,
    fileInputRef,
    statusStreamsRef,
    attachedIds,
    startStatusStream,
    uploadFile,
    ingestUrl,
    attachFile,
    detachFile,
    deleteFile,
    viewFile,
    downloadFile,
    saveFileEdit,
    loadFileVersions,
    restoreFileVersion,
    commitRename,
    loadLibFiles,
    loadAttachedFiles,
    statusColor,
  }
}
