import { useEffect, useState } from 'react'
import { errorText } from '../../lib/api.js'
import { calendarArgs } from './MessageList/Cards.jsx'

export default function useChatActions({ token, conv, mem, settings, catalog, modelParams, showToast, onSignedOut }) {
  const [me, setMe] = useState(null)
  const [pendingCalendarWrite, setPendingCalendarWrite] = useState(null)
  const [breakers, setBreakers] = useState(null)
  const authHeaders = { 'Authorization': `Bearer ${token}` }
  const jsonHeaders = { ...authHeaders, 'Content-Type': 'application/json' }

  useEffect(() => {
    fetch('/api/auth/me', { headers: authHeaders })
      .then(r => { if (r.status === 401) onSignedOut(); return r.ok ? r.json() : null })
      .then(d => { if (d) setMe(d) }).catch(() => {})
    mem.pollMemory()
  }, [])

  useEffect(() => {
    let dead = false
    async function poll() {
      try {
        const r = await fetch('/api/breakers', { headers: authHeaders })
        if (r.ok && !dead) setBreakers(await r.json())
      } catch {}
    }
    poll()
    const id = setInterval(poll, 60000)
    return () => { dead = true; clearInterval(id) }
  }, [conv.loading])

  async function pickModel(id) {
    const next = id === 'auto' ? '' : id
    if (next && !conv.activeConvId && conv.loading) {
      showToast('Wait for this answer, then choose a model.')
      return
    }
    modelParams.setSelectedModel('auto')
    if (!conv.activeConvId) { modelParams.setNextChatModel(next); return }
    if (next === conv.convLockModel) return
    const res = await settings.lockModel(next)
    if (!res.ok) { showToast(`Model not changed: ${res.error}`); catalog.refresh() }
  }

  async function handleAcceptWrite(fact) {
    try {
      const r = await fetch('/api/memory/write', { method: 'POST', headers: jsonHeaders, body: JSON.stringify({ fact }) })
      if (!r.ok) { showToast(`Not saved: ${errorText(r.status, await r.json().catch(() => null))}`); return }
      conv.setPendingWriteFact(null)
      showToast('Saved to memory')
      mem.pollMemory()
    } catch { showToast('Not saved: could not reach the server') }
  }

  async function handleAcceptCalendarWrite(cal) {
    try {
      const r = await fetch('/api/integrations/calendar/execute', { method: 'POST', headers: jsonHeaders, body: JSON.stringify({ op: cal.op, args: calendarArgs(cal) }) })
      if (!r.ok) { showToast(errorText(r.status, await r.json().catch(() => null))); return }
      const data = await r.json()
      setPendingCalendarWrite(null)
      showToast(data.summary || 'Calendar updated')
    } catch { showToast('Calendar not changed: could not reach the server') }
  }

  const lock = conv.activeConvId ? conv.convLockModel : modelParams.nextChatModel
  const chosenModel = modelParams.selectedModel !== 'auto' ? modelParams.selectedModel
    : lock ? catalog.roleKeyForId(lock) || lock : 'auto'
  const chosenModelId = catalog.roleModels[chosenModel]?.id || chosenModel
  const chosenModelDown = !!conv.activeConvId && !!lock && modelParams.selectedModel === 'auto' && settings.convLockModelAvailable === false
  const breakerOpen = chosenModelId !== 'auto' && !!breakers?.models?.[chosenModelId]

  return {
    me, pendingCalendarWrite, setPendingCalendarWrite,
    dismissCalendarWrite: () => setPendingCalendarWrite(null),
    dismissWrite: () => conv.setPendingWriteFact(null),
    pickModel, handleAcceptWrite, handleAcceptCalendarWrite,
    lock, chosenModel, chosenModelId, chosenModelDown, breakerOpen, breakers,
  }
}
