import { useEffect, useMemo, useRef, useState } from 'react'
import s, { LAYERS } from '../../lib/chatStyles.js'
import { errorText } from '../../lib/api.js'
import { fmtDate, parseMemory, computeDiff } from '../../lib/chatUtils.js'

import useConversations from '../../hooks/useConversations.js'
import useMemory from '../../hooks/useMemory.js'
import useFiles from '../../hooks/useFiles.js'
import useModelParams from '../../hooks/useModelParams.js'
import useModelCatalog from '../../hooks/useModelCatalog.js'
import useAdminModels from '../../hooks/useAdminModels.js'
import useSettings from '../../hooks/useSettings.js'
import useToolLogs from '../../hooks/useToolLogs.js'
import useUsage from '../../hooks/useUsage.js'
import useAdmin from '../../hooks/useAdmin.js'
import useInsights from '../../hooks/useInsights.js'
import useSearch from '../../hooks/useSearch.js'
import useScheduledPrompts from '../../hooks/useScheduledPrompts.js'
import useGoals from '../../hooks/useGoals.js'
import useIntegrations from '../../hooks/useIntegrations.js'
import useOnboarding from '../../hooks/useOnboarding.js'
import useVoice from '../../hooks/useVoice.js'
import useNotificationPrefs from '../../hooks/useNotificationPrefs.js'
import useStreamChat from '../../hooks/useStreamChat.js'
import { PanelPropsCtx } from './PanelPropsContext'

import Sidebar from './Sidebar'
import MessageList from './MessageList'
import ModelToolbar from './ModelToolbar'
import SettingsModal from './SettingsModal'
import FileViewer from './FileViewer'
import OnboardingModal from './OnboardingModal'
import TelemetryStrip from './TelemetryStrip'
import Dock, { DOCK_GROUPS } from './Dock'
import Placeholders from './Placeholders'
import CommandPalette from './CommandPalette'
import ModelPicker from './ModelPicker'

export default function Chat({ token, onLogout, onSignedOut }) {
  const conv = useConversations(token, showToast)
  const mem = useMemory(token)
  const settings = useSettings(token, conv.activeConvId, conv.conversations, conv.setConversations)
  const files = useFiles(token, conv.activeConvId)
  const toolLog = useToolLogs(token, conv.activeConvId)
  const usage = useUsage(token)
  const admin = useAdmin(token)
  const insights = useInsights(token)
  const modelParams = useModelParams()
  const catalog = useModelCatalog(token)
  const adminModels = useAdminModels(token)
  const search = useSearch(token)
  const auto   = useScheduledPrompts(token)
  const goals  = useGoals(token)
  const integ  = useIntegrations(token)
  const onboarding = useOnboarding(token)
  const notificationPrefs = useNotificationPrefs(token)
  const voice  = useVoice(token, (text) => conv.setInput(text), showToast)

  const [userRole, setUserRole] = useState(null)
  const [pendingCalendarWrite, setPendingCalendarWrite] = useState(null)
  const [toastMsg, setToastMsg] = useState(null)

  // new-shell state: dock, palette, telemetry, narrow-screen drawers
  const [dockTab, setDockTab] = useState(null)
  const [dockSub, setDockSub] = useState(null)
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [modelsOpen, setModelsOpen] = useState(false)
  const [lastTtft, setLastTtft] = useState(null)
  const [linkFault, setLinkFault] = useState(false)
  const [narrow, setNarrow] = useState(() => window.matchMedia('(max-width: 900px)').matches)
  const [railOpen, setRailOpen] = useState(false)

  const importRef = useRef(null)
  const authHeaders = { 'Authorization': `Bearer ${token}` }

  const [picture, setPicture] = useState(null) // { name, mime, b64 } sent with the next message

  const { send } = useStreamChat({
    picture, setPicture,
    token, conv, modelParams, mem, insights, catalog, onSignedOut,
    onCalendarWrite: setPendingCalendarWrite,
    onTtft: setLastTtft, onLinkState: setLinkFault,
  })

  function openDock(tab, sub) {
    setDockTab(tab)
    setDockSub(sub || DOCK_GROUPS[tab]?.[0]?.[0] || null)
  }

  function setDockTabAndDefault(tab) {
    if (tab === null) { setDockTab(null); return }
    openDock(tab)
  }

  function selectConv(id) {
    conv.selectConv(id)
    if (narrow) setRailOpen(false)
  }

  function showToast(msg) {
    setToastMsg(msg)
    setTimeout(() => setToastMsg(null), 5000)
  }

  // Choose a model for the open chat, or for the next new one. The chat keeps it, also after a
  // reload. 'auto' takes the choice off again. A model button pressed before would win over the
  // choice, so it is let go.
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
      const r = await fetch('/api/memory/write', { method:'POST', headers:{...authHeaders,'Content-Type':'application/json'}, body:JSON.stringify({ fact }) })
      if (r.ok) { conv.setPendingWriteFact(null); showToast('Saved to memory') }
      else showToast(`Not saved: ${errorText(r.status, await r.json().catch(() => null))}`)
    } catch { showToast('Not saved: could not reach the server') }
  }

  function handleDismissWrite() {
    conv.setPendingWriteFact(null)
  }

  async function handleAcceptCalendarWrite(calData) {
    try {
      const r = await fetch('/api/integrations/calendar/execute', {
        method: 'POST', headers: { ...authHeaders, 'Content-Type': 'application/json' },
        body: JSON.stringify({ op: calData.op, args: calData.args })
      })
      if (r.ok) {
        const data = await r.json()
        setPendingCalendarWrite(null)
        showToast(data.summary || 'Calendar event created')
      } else {
        const err = await r.json().catch(() => ({ detail: 'Request failed' }))
        showToast(err.detail || 'Calendar write failed')
      }
    } catch (err) {
      showToast(`Network error: ${err.message}`)
    }
  }

  function handleDismissCalendarWrite() {
    setPendingCalendarWrite(null)
  }

  // The model the next message goes to: a pressed model button wins over the model the chat keeps.
  const lock = conv.activeConvId ? conv.convLockModel : modelParams.nextChatModel
  const chosenModel = modelParams.selectedModel !== 'auto' ? modelParams.selectedModel
    : lock ? catalog.roleKeyForId(lock) || lock : 'auto'
  const chosenModelId = catalog.roleModels[chosenModel]?.id || chosenModel
  // Still the chat's choice, but not answering now: Auto answers until it is back.
  const chosenModelDown = !!conv.activeConvId && !!lock && modelParams.selectedModel === 'auto' && settings.convLockModelAvailable === false

  // memory panel derived
  const sections        = useMemo(() => parseMemory(mem.memData?.content), [mem.memData?.content])
  const projectSections = useMemo(() => parseMemory(mem.memData?.project_summary), [mem.memData?.project_summary])
  const hasMemory       = useMemo(() => mem.memData?.content?.trim() || mem.memData?.project_summary?.trim(), [mem.memData])
  const panelSlide      = 'translateX(0)' // legacy; panels render inside the dock now
  const wordCount       = useMemo(() => hasMemory ? ((mem.memData.content||'')+' '+(mem.memData.project_summary||'')).split(/\s+/).filter(Boolean).length : 0, [hasMemory, mem.memData])
  const diffTarget      = useMemo(() => mem.diffIdx !== null ? mem.memHistory[mem.diffIdx] : null, [mem.diffIdx, mem.memHistory])
  const diffLines       = useMemo(() => diffTarget ? computeDiff((diffTarget.content||'')+'\n'+(diffTarget.project_summary||''), (mem.memData?.content||'')+'\n'+(mem.memData?.project_summary||'')) : [], [diffTarget, mem.memData])

  const ctx = { token, conv, mem, settings, files, toolLog, usage, admin, adminModels, insights, modelParams, catalog, search, auto, goals, integ, chosenModelId, onboarding, notificationPrefs, voice, hasMemory, sections, projectSections, wordCount, panelSlide, diffTarget, diffLines, importRef, selectConv, pickModel, openModels: () => setModelsOpen(true), handleAcceptWrite, handleDismissWrite, showToast, fmtDate }

  // fetch user role on mount
  useEffect(() => {
    fetch('/api/auth/me', { headers: authHeaders })
      .then(r => { if (r.status === 401) onSignedOut(); return r.ok ? r.json() : null })
      .then(d => { if (d) setUserRole(d.role) }).catch(() => {})
  }, [])

  // auto-dismiss last session banner after 8s
  useEffect(() => {
    if (!conv.lastSession) return
    const tid = setTimeout(() => conv.setLastSession(''), 8000)
    return () => clearTimeout(tid)
  }, [conv.lastSession])

  // Ctrl+K / ⌘K opens the command palette
  useEffect(() => {
    function onKey(e) {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setPaletteOpen(o => !o)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  // narrow-screen tracking (rail/dock collapse to drawers)
  useEffect(() => {
    const mq = window.matchMedia('(max-width: 900px)')
    const onChange = e => setNarrow(e.matches)
    mq.addEventListener('change', onChange)
    return () => mq.removeEventListener('change', onChange)
  }, [])

  // wrappers must be flex so the sidebar/dock stretch to full column height —
  // a block wrapper collapses them to content height (no conv-list/pane scroll)
  const railStyle = narrow
    ? { display:'flex', position:'absolute', top:0, bottom:0, left:0, zIndex:LAYERS.panel, transform: railOpen ? 'translateX(0)' : 'translateX(-100%)', transition:'transform 0.15s ease-out' }
    : { display:'flex', minHeight:0 }
  const dockStyle = narrow
    ? { display:'flex', position:'absolute', top:'34px', bottom:0, right:0, zIndex:LAYERS.panel, maxWidth:'85vw' }
    : { display:'flex', minHeight:0 }

  return (
    <PanelPropsCtx.Provider value={ctx}>
      <div style={s.root}>
        <div style={{ display:'flex', flexDirection:'column', flex:1, minWidth:0 }}>
          <TelemetryStrip
            lastTtft={lastTtft} linkFault={linkFault}
            dockTab={dockTab} setDockTab={setDockTabAndDefault}
            onOpenPalette={() => setPaletteOpen(true)}
            onLogout={onLogout} userRole={userRole}
            narrow={narrow} onToggleRail={() => setRailOpen(o => !o)}
          />
          <div style={s.shellBody}>
            <div style={railStyle}>
              {(!narrow || railOpen) && (
                <Sidebar
                  conversations={conv.conversations}
                  activeConvId={conv.activeConvId}
                  selectConv={selectConv}
                  convSearch={conv.convSearch}
                  setConvSearch={conv.setConvSearch}
                  searchResults={conv.searchResults}
                  searchLoading={conv.searchLoading}
                  newChat={conv.newChat}
                  deleteConv={conv.deleteConv}
                  renameConv={conv.renameConv}
                  exportConv={conv.exportConv}
                />
              )}
            </div>

            <div style={s.chat}>
              <MessageList
                messages={conv.messages}
                activeConvId={conv.activeConvId}
                emptyNote={conv.emptyNote}
                bottomRef={conv.bottomRef}
                proactive={conv.proactive}
                setProactive={conv.setProactive}
                setMessages={conv.setMessages}
                pendingWriteFact={conv.pendingWriteFact}
                onAcceptWrite={handleAcceptWrite}
                onDismissWrite={handleDismissWrite}
                lastSession={conv.lastSession}
                pendingCalendarWrite={pendingCalendarWrite}
                onAcceptCalendarWrite={handleAcceptCalendarWrite}
                onDismissCalendarWrite={handleDismissCalendarWrite}
                toastMsg={toastMsg}
                onOpenMemory={() => openDock('mind', 'memory')}
                labelFor={catalog.labelFor}
                roleKeyForId={catalog.roleKeyForId}
              />

              <Placeholders emptyChat={conv.messages.length === 0} onPick={conv.setInput} />

              <ModelToolbar
                selectedModel={chosenModel}
                selectedModelDown={chosenModelDown}
                setSelectedModel={modelParams.setSelectedModel}
                compareMode={modelParams.compareMode}
                setCompareMode={modelParams.setCompareMode}
                paramsOpen={modelParams.paramsOpen}
                setParamsOpen={modelParams.setParamsOpen}
                tempEnabled={modelParams.tempEnabled}
                setTempEnabled={modelParams.setTempEnabled}
                temperature={modelParams.temperature}
                setTemperature={modelParams.setTemperature}
                tokensEnabled={modelParams.tokensEnabled}
                setTokensEnabled={modelParams.setTokensEnabled}
                maxTokens={modelParams.maxTokens}
                setMaxTokens={modelParams.setMaxTokens}
                topPEnabled={modelParams.topPEnabled}
                setTopPEnabled={modelParams.setTopPEnabled}
                topP={modelParams.topP}
                setTopP={modelParams.setTopP}
                attachedFiles={files.attachedFiles}
                detachFile={files.detachFile}
                input={conv.input}
                setInput={conv.setInput}
                loading={conv.loading}
                send={send}
                voice={voice}
                picture={picture} setPicture={setPicture} onPictureError={showToast}
                catalog={catalog}
                onPickModel={pickModel}
                onOpenModels={() => setModelsOpen(true)}
                compareModels={modelParams.compareModels}
                setCompareModels={modelParams.setCompareModels}
              />
            </div>

            <div style={dockStyle}>
              <Dock tab={dockTab} sub={dockSub} setTab={setDockTabAndDefault} setSub={setDockSub} userRole={userRole} />
            </div>
          </div>
        </div>

        {settings.settingsOpen && (
          <div style={{ position:'absolute', inset:0, background:'rgba(4,8,14,0.6)', zIndex:LAYERS.settingsModal - 1 }}
            onClick={() => settings.setSettingsOpen(false)} />
        )}

        <SettingsModal />
        <FileViewer />
        <ModelPicker open={modelsOpen} onClose={() => setModelsOpen(false)} catalog={catalog}
          currentId={chosenModelId} onPick={id => { modelParams.setCompareMode(false); pickModel(id) }} />
        <OnboardingModal />
        <CommandPalette
          open={paletteOpen}
          onClose={() => setPaletteOpen(false)}
          openDock={openDock}
          onLogout={onLogout}
          onToast={showToast}
        />
      </div>
    </PanelPropsCtx.Provider>
  )
}
