import { useEffect, useMemo, useRef, useState } from 'react'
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

import useToast from './useToast.js'
import useChatActions from './useChatActions.js'
import Sidebar from './Sidebar'
import Head from './Head'
import MessageList from './MessageList'
import Composer from './Composer'
import { RenameDialog } from './ChatActions.jsx'
import Protected from './Protected.jsx'
import SettingsModal from './SettingsModal'
import FileViewer from './FileViewer'
import OnboardingModal from './OnboardingModal'
import Dock, { DOCK_GROUPS } from './Dock'
import Placeholders from './Placeholders'
import CommandPalette from './CommandPalette'
import ModelPicker from './ModelPicker'

export default function Chat({ token, onLogout, onSignedOut }) {
  const [toast, showToast] = useToast()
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

  const [picture, setPicture] = useState(null)
  const [dockTab, setDockTab] = useState(null)
  const [dockSub, setDockSub] = useState(null)
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [modelsOpen, setModelsOpen] = useState(false)
  const [lastTtft, setLastTtft] = useState(null)
  const [linkFault, setLinkFault] = useState(false)
  const [sideOpen, setSideOpen] = useState(false)
  const [renaming, setRenaming] = useState(null)
  const [protectedOpen, setProtectedOpen] = useState(false)
  const importRef = useRef(null)

  const act = useChatActions({ token, conv, mem, settings, catalog, modelParams, showToast, onSignedOut })
  const userRole = act.me?.role

  const { send } = useStreamChat({
    picture, setPicture,
    token, conv, modelParams, mem, insights, catalog, onSignedOut,
    onCalendarWrite: act.setPendingCalendarWrite,
    onTtft: setLastTtft, onLinkState: setLinkFault,
  })

  const [resend, setResend] = useState(false)
  useEffect(() => { if (resend) { setResend(false); send({ preventDefault() {} }) } }, [resend])
  function retry(text) { conv.setInput(text); setResend(true) }

  function openDock(tab, sub) {
    setSideOpen(false)
    setDockTab(tab)
    setDockSub(sub || DOCK_GROUPS[tab]?.[0]?.[0] || null)
  }

  function selectConv(id) {
    if (id !== conv.activeConvId) setLastTtft(null)
    conv.selectConv(id)
    setSideOpen(false)
  }

  function newChat() {
    setLastTtft(null)
    conv.newChat()
    setSideOpen(false)
  }

  function openSettings() {
    setSideOpen(false)
    if (conv.activeConvId) settings.setSettingsOpen(true)
    else openDock('ops')
  }

  const sections        = useMemo(() => parseMemory(mem.memData?.content), [mem.memData?.content])
  const projectSections = useMemo(() => parseMemory(mem.memData?.project_summary), [mem.memData?.project_summary])
  const hasMemory       = useMemo(() => mem.memData?.content?.trim() || mem.memData?.project_summary?.trim(), [mem.memData])
  const panelSlide      = 'translateX(0)' // legacy; panels render inside the dock now
  const wordCount       = useMemo(() => hasMemory ? ((mem.memData.content||'')+' '+(mem.memData.project_summary||'')).split(/\s+/).filter(Boolean).length : 0, [hasMemory, mem.memData])
  const diffTarget      = useMemo(() => mem.diffIdx !== null ? mem.memHistory[mem.diffIdx] : null, [mem.diffIdx, mem.memHistory])
  const diffLines       = useMemo(() => diffTarget ? computeDiff((diffTarget.content||'')+'\n'+(diffTarget.project_summary||''), (mem.memData?.content||'')+'\n'+(mem.memData?.project_summary||'')) : [], [diffTarget, mem.memData])

  const factCount = useMemo(() => ((mem.memData?.content || '') + '\n' + (mem.memData?.project_summary || ''))
    .split('\n').filter(l => l.trim() && !/^\s*\[[A-Z]+\]\s*$/.test(l)).length, [mem.memData])

  const ctx = { token, conv, mem, settings, files, toolLog, usage, admin, adminModels, insights, modelParams, catalog, search, auto, goals, integ, chosenModelId: act.chosenModelId, onboarding, notificationPrefs, voice, hasMemory, sections, projectSections, wordCount, panelSlide, diffTarget, diffLines, importRef, selectConv, pickModel: act.pickModel, openModels: () => setModelsOpen(true), handleAcceptWrite: act.handleAcceptWrite, handleDismissWrite: act.dismissWrite, showToast, fmtDate }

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

  const empty = !conv.activeConvId && conv.messages.length === 0
  const trouble = linkFault ? 'The last answer did not come through. Send it again in a moment.'
    : act.chosenModelDown || act.breakerOpen ? `${catalog.labelFor(act.chosenModelId)} is not answering right now. Auto answers until it is back.`
    : null

  return (
    <PanelPropsCtx.Provider value={ctx}>
      <div id="app" className={sideOpen ? 'side-open' : ''}>
        <Sidebar conv={conv} username={act.me?.username} fileCount={files.libFiles?.length}
          onOpen={selectConv} onNew={newChat}
          onSearch={() => { setSideOpen(false); setPaletteOpen(true) }}
          onFiles={() => openDock('files')}
          onRename={setRenaming} onSettings={openSettings} onProtected={() => setProtectedOpen(true)}
          onSignOut={onLogout} onClose={() => setSideOpen(false)} />

        <main id="main" className={empty ? 'empty' : ''} tabIndex={-1}>
          <Head conv={conv} factCount={factCount} unread={insights.unreadCount} memOpen={dockTab === 'mind'}
            onMemory={() => dockTab === 'mind' ? setDockTab(null) : openDock('mind', 'memory')}
            onMenu={() => setSideOpen(true)} onRename={setRenaming} onSettings={openSettings}
            onProtected={() => setProtectedOpen(true)} />
          {trouble && <div id="trouble" role="status">{trouble}</div>}
          <div id="scroll">
            <MessageList conv={conv} files={files} catalog={catalog} ttft={lastTtft} onRetry={retry} onOpenChat={selectConv}
              onAcceptWrite={act.handleAcceptWrite} onDismissWrite={act.dismissWrite}
              pendingCalendarWrite={act.pendingCalendarWrite} onAcceptCalendarWrite={act.handleAcceptCalendarWrite}
              onDismissCalendarWrite={act.dismissCalendarWrite} />
          </div>
          <div id="foot">
            <div id="sugg">
              {conv.proactive && (
                <div className="col"><div className="card" role="status">
                  <p className="wrap">{conv.proactive}</p>
                  <button type="button" className="text" onClick={() => conv.setProactive(null)}>Dismiss</button>
                </div></div>
              )}
            </div>
            <Composer conv={conv} files={files} catalog={catalog} modelParams={modelParams} voice={voice} send={send}
              picture={picture} setPicture={setPicture} chosen={act.chosenModel} down={act.chosenModelDown} locked={!!act.lock}
              onPickModel={act.pickModel} onOpenModels={() => setModelsOpen(true)}
              onPickFiles={() => openDock('files')} onError={showToast} />
            <Placeholders emptyChat={conv.messages.length === 0} onPick={conv.setInput} />
            <div id="noteslot"><div className="note" role="status">{toast}</div></div>
          </div>
        </main>

        {dockTab && (
          <div style={{ display: 'flex', minHeight: 0, position: 'relative', zIndex: 16 }}>
            <Dock tab={dockTab} sub={dockSub} setTab={t => t ? openDock(t) : setDockTab(null)} setSub={setDockSub} userRole={userRole} />
          </div>
        )}
      </div>

      {settings.settingsOpen && (
        <div className="veil" onClick={() => settings.setSettingsOpen(false)} />
      )}
      <SettingsModal />
      <FileViewer />
      <ModelPicker open={modelsOpen} onClose={() => setModelsOpen(false)} catalog={catalog}
        currentId={act.chosenModelId} onPick={id => { modelParams.setCompareMode(false); act.pickModel(id) }} />
      <OnboardingModal />
      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} openDock={openDock} onLogout={onLogout} onToast={showToast} />
      {renaming && <RenameDialog chat={renaming} conv={conv} onClose={() => setRenaming(null)} />}
      {protectedOpen && <Protected onClose={() => setProtectedOpen(false)} />}
    </PanelPropsCtx.Provider>
  )
}
