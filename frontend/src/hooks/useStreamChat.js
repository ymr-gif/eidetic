import { COMPARE_MODELS } from '../lib/chatConstants.js'

export default function useStreamChat({ token, conv, modelParams, mem, insights, catalog, onSignedOut, onCalendarWrite, onTtft, onLinkState, picture, setPicture }) {
  const authHeaders = { 'Authorization': `Bearer ${token}` }

  function buildBody(text, convId = conv.activeConvId) {
    const body = { message: text, conversation_id: convId }
    if (modelParams.selectedModel !== 'auto') body.model_override = modelParams.selectedModel
    // a new chat keeps the model picked for it; an open chat has its own already
    else if (!convId && modelParams.nextChatModel) body.locked_model = modelParams.nextChatModel
    if (modelParams.compareMode) {
      body.compare = true
      if (modelParams.compareModels && modelParams.compareModels.length) body.compare_models = modelParams.compareModels
    }
    // compare mode has no picture support in the backend, so never send one there
    if (picture && !modelParams.compareMode) {
      body.image_b64 = picture.b64
      body.image_mime_type = picture.mime
    }
    if (modelParams.tempEnabled)   body.temperature = modelParams.temperature
    if (modelParams.tokensEnabled) body.max_tokens  = modelParams.maxTokens
    if (modelParams.topPEnabled)   body.top_p       = modelParams.topP
    return body
  }

  async function send(e) {
    e.preventDefault()
    const text = conv.input.trim(); if (!text || conv.loading) return
    const isCompare = modelParams.compareMode
    const userId = conv.nextId.current++, aiId = conv.nextId.current++
    conv.setInput(''); conv.setLoading(true); conv.setProactive(null); conv.setPendingWriteFact(null); if (onCalendarWrite) onCalendarWrite(null); conv.setLastSession('')

    if (isCompare) {
      // Best-effort initial order so the layout isn't empty before `compare_start` lands (it's
      // the very first SSE event, so this is usually overwritten within one network round trip).
      // Prefer the live catalog's de-duplicated default (falls back to the static list before
      // the catalog fetch resolves).
      const liveDefault = (catalog?.defaultCompareIds && catalog.defaultCompareIds.length) ? catalog.defaultCompareIds : COMPARE_MODELS
      const initialOrder = (modelParams.compareModels && modelParams.compareModels.length) ? modelParams.compareModels : liveDefault
      conv.setMessages(prev => [...prev,
        { id: userId, role: 'user', text, streaming: false },
        { id: aiId, role: 'compare', compareOrder: initialOrder, compareLabels: {},
          responses: Object.fromEntries(initialOrder.map(m => [m, { text: '', streaming: true }])) },
      ])
    } else {
      conv.setMessages(prev => [...prev,
        { id: userId, role: 'user', text, streaming: false },
        { id: aiId, role: 'ai', text: '', model: null, streaming: true },
      ])
    }

    // What this message was sent to, to compare with who answered.
    let requestBody = buildBody(text)
    const askedKey = requestBody.model_override || requestBody.locked_model || conv.convLockModel || 'auto'
    const askedRole = catalog?.roleModels?.[askedKey]
    const askedId = askedKey === 'auto' ? null : askedRole ? (catalog.entryFor(askedRole.id)?.effective || askedRole.id) : askedKey
    // Text already on screen stays; the reason goes under it. With no text the reason is the message.
    const failAnswer = reason => conv.setMessages(prev => prev.map(m => m.id !== aiId ? m
      : m.role === 'ai' && m.text ? { ...m, streaming: false, note: reason }
      : { ...m, role: 'err', text: reason, note: '', streaming: false }))

    const t0 = performance.now()
    let ttftReported = false
    let modelDown = ''
    try {
      const post = () => fetch('/api/chat/stream', {
        method: 'POST', headers: { ...authHeaders, 'Content-Type': 'application/json' },
        body: JSON.stringify(requestBody),
      })
      let res = await post()
      if (res.status === 404 && requestBody.conversation_id) {
        // The open chat is gone, for example after a demo account was cleared: start a new one with this message.
        conv.setActiveConvId(null)
        conv.setMessages(prev => prev.filter(m => m.id === userId || m.id === aiId))
        requestBody = buildBody(text, null)
        res = await post()
      }
      if (res.status === 401) { onSignedOut(); return }
      if (!res.ok) {
        // 422 here is a pre-stream rejection (e.g. compare_models: too_many_compare_models /
        // model_unavailable on the first bad id) — surface the backend's detail instead of a flat message.
        const data = await res.json().catch(() => ({}))
        const detail = typeof data.detail === 'string' ? data.detail : data.detail?.error
        const text = res.status === 429 ? 'That was a lot of messages at once. Try again in a minute.'
          : detail === 'model_unavailable' ? "That model isn't offered any more. Pick another."
          : detail === 'too_many_compare_models' ? 'Too many models selected to compare (max 4).'
          : detail || `Request failed (${res.status})`
        if (detail === 'model_unavailable') { modelParams.setNextChatModel(''); catalog?.refresh() }
        conv.setMessages(prev => prev.map(m => m.id === aiId ? { ...m, role: 'err', text, streaming: false } : m))
        if (onLinkState) onLinkState(true)
        return
      }
      if (!isCompare) setPicture?.(null)

      const reader = res.body.getReader(), decoder = new TextDecoder(); let buffer = ''
      while (true) {
        const { done, value } = await reader.read(); if (done) break
        buffer += decoder.decode(value, { stream: true })
        const lines = buffer.split('\n'); buffer = lines.pop()
        for (const line of lines) {
          if (!line.startsWith('data: ')) continue
          const raw = line.slice(6).trim(); if (!raw) continue
          try {
            const event = JSON.parse(raw)
            if (event.type === 'compare_start') {
              const order = (event.models || []).map(mm => mm.id)
              const labels = Object.fromEntries((event.models || []).map(mm => [mm.id, mm.label]))
              conv.setMessages(prev => prev.map(m => m.id === aiId
                ? { ...m, compareOrder: order, compareLabels: labels,
                    responses: Object.fromEntries(order.map(id => [id, { text: '', streaming: true }])) }
                : m))
            }
            if (event.type === 'token' && !ttftReported) {
              ttftReported = true
              if (onTtft) onTtft(performance.now() - t0)
              if (onLinkState) onLinkState(false)
            }
            if (event.type === 'token' && typeof event.content !== 'string') continue // usage numbers, not text
            if (event.type === 'compare_error') {
              conv.setMessages(prev => prev.map(m => m.id === aiId
                ? { ...m, responses: { ...m.responses, [event.model]: { ...m.responses[event.model], streaming: false, error: event.message || 'No answer' } } }
                : m))
            } else if (event.type === 'token') {
              if (isCompare) {
                const model = event.model
                conv.setMessages(prev => prev.map(m => m.id === aiId
                  ? { ...m, responses: { ...m.responses, [model]: { ...m.responses[model], text: (m.responses[model]?.text||'') + event.content } } }
                  : m))
              } else {
                conv.setMessages(prev => prev.map(m => m.id === aiId ? { ...m, text: m.text + event.content } : m))
              }
            } else if (event.type === 'preamble_discard') {
              // streamed tokens were pre-tool preamble — clear them; real answer follows
              if (isCompare) {
                const model = event.model
                conv.setMessages(prev => prev.map(m => m.id === aiId
                  ? { ...m, responses: { ...m.responses, [model]: { ...m.responses[model], text: '' } } }
                  : m))
              } else {
                conv.setMessages(prev => prev.map(m => m.id === aiId ? { ...m, text: '' } : m))
              }
            } else if (event.type === 'done') {
              if (isCompare) {
                conv.setMessages(prev => prev.map(m => m.id === aiId
                  ? { ...m, responses: Object.fromEntries(Object.entries(m.responses).map(([k,v]) => [k, { ...v, streaming: false, error: v.error || (v.text ? '' : 'No answer') }])) }
                  : m))
              } else {
                // The backend's own sentence about the model comes first; else say who answered.
                const modelNotice = (event.activity || []).find(a => a.stage === 'model' && a.level === 'error')?.detail || ''
                const swapped = askedId && event.model?.includes('/') && event.model !== askedId
                const modelNote = modelDown || modelNotice || (swapped ? `${catalog.labelFor(event.model)} answered this one, not ${catalog.labelFor(askedId)}.` : '')
                conv.setMessages(prev => prev.map(m => m.id === aiId ? { ...m, note: modelNote || m.note, model: event.model, streaming: false, promptTokens: event.prompt_tokens, completionTokens: event.completion_tokens, totalTokens: event.total_tokens, costUsd: event.cost_usd, provenance: event.provenance || [], queryType: event.query_type || '', srcCount: event.src_count ?? 0, webSearched: event.web_searched ?? false, urlFetched: event.url_fetched ?? false, grounding: event.grounding || null, intent: event.intent || '', activity: event.activity || [] } : m))
                mem.setMemTick(t => t + 1)
                setTimeout(() => { if (mem.memTab === 'graph') insights.loadGraphStats() }, 2000)
              }
              if (event.last_session) conv.setLastSession(event.last_session)
              const cid = event.conversation_id
              if (cid) {
                modelParams.setNextChatModel('') // the chat has it now
                if (cid !== conv.activeConvId) conv.justMade.current = cid
                conv.setActiveConvId(cid)
                conv.setConversations(prev => {
                  const exists = prev.find(c => c.id === cid)
                  if (exists) return [{ ...exists, updated_at: new Date().toISOString() }, ...prev.filter(c => c.id !== cid)]
                  return [{ id: cid, title: text.slice(0, 60), updated_at: new Date().toISOString(), memory_enabled: true, system_prompt: '', locked_model: requestBody.locked_model || '' }, ...prev]
                })
              }
            } else if (event.type === 'tool_call') {
              conv.setMessages(prev => prev.map(m => m.id === aiId
                ? { ...m, toolCalls: [...(m.toolCalls || []), { name: event.name, args: event.args, result: null }] }
                : m))
            } else if (event.type === 'tool_result') {
              conv.setMessages(prev => prev.map(m => m.id === aiId
                ? { ...m, toolCalls: (m.toolCalls || []).map((tc, i) =>
                    i === (m.toolCalls.length - 1) ? { ...tc, result: event.content } : tc
                  )}
                : m))
            } else if (event.type === 'ask_user') {
              conv.setMessages(prev => prev.map(m => m.id === aiId ? { ...m, askUser: event.question } : m))
            } else if (event.type === 'confirm_write_memory') {
              conv.setPendingWriteFact(event.fact)
            } else if (event.type === 'confirm_calendar_write') {
              if (onCalendarWrite) onCalendarWrite({ op: event.op, args: event.args, summary: event.summary })
            } else if (event.type === 'status' && event.code === 'chosen_model_down') {
              // Auto answers this one. The choice stays: the next message tries the model again.
              modelDown = event.detail || 'The model you chose did not answer, so Auto did.'
              conv.setMessages(prev => prev.map(m => m.id === aiId ? { ...m, note: modelDown } : m))
            } else if (event.type === 'proactive') {
              conv.setProactive(event.content)
            } else if (event.type === 'error') {
              failAnswer(event.message || 'Error')
            }
          } catch { /* ignore */ }
        }
      }
    } catch (err) {
      failAnswer(`Network error: ${err.message}`)
      if (onLinkState) onLinkState(true)
    } finally { conv.setLoading(false) }
  }

  return { send, buildBody }
}
