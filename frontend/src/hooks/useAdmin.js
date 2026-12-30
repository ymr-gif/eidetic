import { useState, useCallback, useEffect } from 'react'
import { apiCall } from '../lib/api.js'

export default function useAdmin(token) {
  const [inviteOpen, setInviteOpen] = useState(false)
  const [inviteList, setInviteList] = useState([])
  const [inviteLoading, setInviteLoading] = useState(false)
  const [newToken, setNewToken] = useState('')
  const [tokenGenerating, setTokenGenerating] = useState(false)
  const [reEmbedding, setReEmbedding] = useState(false)
  const [reEmbedMsg, setReEmbedMsg] = useState('')

  const [reEmbedOk, setReEmbedOk] = useState(true)
  const [inviteEmail, setInviteEmail] = useState('')
  const [inviteNote, setInviteNote] = useState(null)

  const loadInvites = useCallback(async () => {
    setInviteLoading(true)
    const res = await apiCall(token, 'GET', '/api/auth/invites')
    if (res.ok) setInviteList(res.data || [])
    setInviteNote(res.ok ? null : { ok: false, text: res.error })
    setInviteLoading(false)
  }, [token])

  useEffect(() => {
    if (!inviteOpen) return
    loadInvites()
  }, [inviteOpen])

  async function generateInvite() {
    setTokenGenerating(true)
    setNewToken('')
    const email = inviteEmail.trim()
    const res = await apiCall(token, 'POST', `/api/auth/invite${email ? `?email=${encodeURIComponent(email)}` : ''}`)
    if (res.ok) { setNewToken(res.data.token); setInviteEmail(''); await loadInvites() }
    else setInviteNote({ ok: false, text: res.error })
    setTokenGenerating(false)
  }

  async function triggerReEmbed() {
    if (!window.confirm('Re-embed every file chunk and message for all users?')) return
    setReEmbedding(true)
    setReEmbedMsg('')
    const res = await apiCall(token, 'POST', '/api/admin/re-embed')
    setReEmbedOk(res.ok)
    setReEmbedMsg(res.ok ? `Queued ${res.data?.queued} chunks` : res.error)
    setReEmbedding(false)
  }

  return {
    inviteOpen, setInviteOpen,
    inviteList,
    inviteLoading,
    newToken,
    tokenGenerating,
    reEmbedding,
    reEmbedMsg, reEmbedOk,
    inviteEmail, setInviteEmail, inviteNote,
    loadInvites,
    generateInvite,
    triggerReEmbed,
  }
}
