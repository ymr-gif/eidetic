import { useState, useRef, useEffect } from 'react'
import { apiCall, errorText } from '../lib/api.js'

const LOADING = 'Loading…'
const ABORTED = /^⚠️ Turn aborted: /   // how the backend saves a message that got no answer

// A saved message as the chat shows it.
function fromSaved(m) {
  if (m.compare) return {
    role: 'compare', compareOrder: m.compare.map(c => c.id),
    compareLabels: Object.fromEntries(m.compare.map(c => [c.id, c.label])),
    responses: Object.fromEntries(m.compare.map(c => [c.id, { text: c.text, error: c.error, streaming: false }])),
  }
  if (m.role === 'assistant' && ABORTED.test(m.content)) return { role: 'err', text: m.content.replace(ABORTED, ''), streaming: false }
  return { role: m.role === 'assistant' ? 'ai' : 'user', text: m.content, model: m.model, streaming: false, promptTokens: m.prompt_tokens, completionTokens: m.completion_tokens, totalTokens: m.total_tokens, costUsd: m.cost_usd, grounding: m.grounding || null, queryType: m.query_type || '', srcCount: m.src_count ?? 0, activity: m.activity_trace || [], provenance: m.provenance || [] }
}

export default function useConversations(token, onError) {
  const [conversations, setConversations] = useState([])
  const [activeConvId, setActiveConvId] = useState(() => localStorage.getItem('nim_active_conv') || null)
  const [messages, setMessages] = useState([])
  const [emptyNote, setEmptyNote] = useState(LOADING)   // shown while an open chat has no messages
  const [input, setInput] = useState('')
  const [loading, setLoading] = useState(false)

  // conversation settings
  const activeRow = conversations.find(c => c.id === activeConvId)
  const convSysPrompt = activeRow?.system_prompt || ''
  const convLockModel = activeRow?.locked_model || ''

  // sidebar conversation search
  const [convSearch, setConvSearch] = useState('')
  const [searchResults, setSearchResults] = useState(null)
  const [searchLoading, setSearchLoading] = useState(false)

  // last session continuity banner
  const [lastSession, setLastSession] = useState('')

  // proactive suggestion
  const [proactive, setProactive] = useState(null)

  // memory write confirmation
  const [pendingWriteFact, setPendingWriteFact] = useState(null)

  const authHeaders = { 'Authorization': `Bearer ${token}` }
  const nextId = useRef(0)
  // a chat this page has just made: its messages are on screen already, so they are not loaded again
  const justMade = useRef(null)
  const bottomRef = useRef(null)

  useEffect(() => { bottomRef.current?.scrollIntoView({ behavior: 'smooth' }) }, [messages])

  useEffect(() => {
    fetch('/api/conversations', { headers: authHeaders })
      .then(r => r.ok ? r.json() : [])
      .then(setConversations).catch(() => {})
  }, [])

  useEffect(() => {
    if (activeConvId) localStorage.setItem('nim_active_conv', activeConvId)
    else localStorage.removeItem('nim_active_conv')
  }, [activeConvId])

  useEffect(() => {
    if (!activeConvId) return
    if (justMade.current === activeConvId) { justMade.current = null; return }
    let left = false   // another chat was opened meanwhile
    setEmptyNote(LOADING)
    fetch(`/api/conversations/${activeConvId}/messages`, { headers: authHeaders })
      .then(async r => {
        if (left) return
        if (r.status === 404) { setActiveConvId(null); return }   // the chat is gone, for example after a demo account was cleared
        if (!r.ok) throw new Error(r.status)
        const saved = await r.json()
        if (left) return
        // a message sent while this was loading is on screen already, so it stays
        setMessages(prev => [...saved.map(m => ({ id: nextId.current++, ...fromSaved(m) })), ...prev])
        setEmptyNote('No messages were saved in this chat.')
      })
      .catch(() => { if (!left) setEmptyNote('This chat could not be loaded. Reload the page to try again.') })
    return () => { left = true }
  }, [activeConvId])

  useEffect(() => {
    if (!convSearch.trim()) { setSearchResults(null); return }
    const tid = setTimeout(async () => {
      setSearchLoading(true)
      try {
        const qs = new URLSearchParams({ q: convSearch.trim() })
        const r = await fetch(`/api/conversations?${qs}`, { headers: authHeaders })
        if (r.ok) setSearchResults(await r.json())
      } catch { /* ignore */ } finally { setSearchLoading(false) }
    }, 350)
    return () => clearTimeout(tid)
  }, [convSearch])

  function newChat() { setActiveConvId(null); setMessages([]); setInput('') }

  function selectConv(id) {
    if (id === activeConvId) return
    setActiveConvId(id); setMessages([])
  }

  async function deleteConv(e, id) {
    e.stopPropagation()
    if (!window.confirm('Delete this conversation?')) return
    const r = await apiCall(token, 'DELETE', `/api/conversations/${id}`)
    if (!r.ok) { onError?.(`Not deleted: ${r.error}`); return }
    setConversations(prev => prev.filter(c => c.id !== id))
    if (activeConvId === id) newChat()
  }

  async function renameConv(id, title) {
    const r = await apiCall(token, 'PATCH', `/api/conversations/${id}`, { title })
    if (!r.ok) { onError?.(`Not renamed: ${r.error}`); return }
    const named = rows => rows && rows.map(c => c.id === id ? { ...c, title: r.data?.title || title } : c)
    setConversations(named); setSearchResults(named)
  }

  async function exportConv(convId, title, format = 'markdown') {
    try {
      const r = await fetch(`/api/conversations/${convId}/export?format=${format}`, { headers: authHeaders })
      if (!r.ok) { onError?.(`Export failed: ${errorText(r.status, await r.json().catch(() => null))}`); return }
      const blob = await r.blob()
      const url  = URL.createObjectURL(blob)
      const a    = document.createElement('a')
      a.href = url; a.download = `${(title || 'conversation').slice(0,40).replace(/[^a-z0-9 _-]/gi, '_')}.${format === 'json' ? 'json' : 'md'}`
      a.click(); URL.revokeObjectURL(url)
    } catch { onError?.('Export failed: could not reach the server') }
  }

  return {
    conversations, setConversations,
    activeConvId, setActiveConvId,
    messages, setMessages, emptyNote,
    input, setInput,
    loading, setLoading,
    convSysPrompt,
    convLockModel,
    convSearch, setConvSearch,
    searchResults, setSearchResults,
    searchLoading,
    lastSession, setLastSession,
    proactive, setProactive,
    pendingWriteFact, setPendingWriteFact,
    nextId,
    justMade,
    bottomRef,
    newChat,
    selectConv,
    deleteConv,
    renameConv,
    exportConv,
  }
}
