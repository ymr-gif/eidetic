import { useEffect, useMemo, useRef, useState } from 'react'
import { fmtDate } from '../../lib/chatUtils.js'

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
import SettingsDialog from './SettingsDialog'
import SearchDialog from './SearchDialog'
import MemoryDrawer from './MemoryDrawer'
import { count } from './MemoryDrawer/factLines.js'
import GraphDialog from './GraphDialog'
import FilesPanel from './FilesPanel'
import FileViewer from './FileViewer'
import Guide from './Guide.jsx'
import Placeholders from './Placeholders'
import ModelPicker from './ModelPicker'
import useDialogs from './useDialogs.js'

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

  const dialogs = useDialogs({ settings, files, setSideOpen })
  const { openMemory, openSettings, memTab } = dialogs
  const factCount = useMemo(() => count(mem.memData).facts, [mem.memData])

  const ctx = { token, conv, mem, settings, files, toolLog, usage, admin, adminModels, insights, modelParams, catalog, search, auto, goals, integ, chosenModelId: act.chosenModelId, onboarding, notificationPrefs, voice, importRef, selectConv, pickModel: act.pickModel, openModels: () => setModelsOpen(true), handleAcceptWrite: act.handleAcceptWrite, handleDismissWrite: act.dismissWrite, showToast, fmtDate }

  const go = {
    newChat, memory: openMemory, settings: openSettings, signOut: onLogout,
    graph: () => dialogs.setGraphOpen(true), files: dialogs.openFiles,
  }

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
      <div id="app" className={[sideOpen && 'side-open', memTab && 'mem-open'].filter(Boolean).join(' ')}>
        <Sidebar conv={conv} username={act.me?.username} fileCount={files.libFiles?.length}
          onOpen={selectConv} onNew={newChat}
          onSearch={() => { setSideOpen(false); setPaletteOpen(true) }}
          onFiles={dialogs.openFiles}
          onRename={setRenaming} onSettings={() => openSettings('account')} onProtected={() => setProtectedOpen(true)}
          onSignOut={onLogout} onClose={() => setSideOpen(false)} />

        <main id="main" className={empty ? 'empty' : ''} tabIndex={-1}>
          <Head conv={conv} factCount={factCount} unread={insights.unreadCount} memOpen={!!memTab}
            onMemory={() => memTab ? dialogs.setMemTab(null) : openMemory('facts')}
            onMenu={() => setSideOpen(true)} onRename={setRenaming} onSettings={() => openSettings('chat')}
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
              <Guide />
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
              onPickFiles={dialogs.openFiles} onError={showToast} />
            <Placeholders emptyChat={conv.messages.length === 0} onPick={conv.setInput} />
            <div id="noteslot"><div className="note" role="status">{toast}</div></div>
          </div>
        </main>

        {memTab && <MemoryDrawer tab={memTab} setTab={dialogs.setMemTab} onClose={() => dialogs.setMemTab(null)} onGraph={() => dialogs.setGraphOpen(true)} />}
      </div>

      <SettingsDialog tab={dialogs.settingsTab} setTab={dialogs.setSettingsTab} userRole={userRole} ttft={lastTtft} />
      {dialogs.graphOpen && <GraphDialog onClose={() => dialogs.setGraphOpen(false)} />}
      <FilesPanel />
      <FileViewer />
      <ModelPicker open={modelsOpen} onClose={() => setModelsOpen(false)} catalog={catalog}
        currentId={act.chosenModelId} onPick={id => { modelParams.setCompareMode(false); act.pickModel(id) }} />
      {paletteOpen && <SearchDialog onClose={() => setPaletteOpen(false)} go={go} />}
      {renaming && <RenameDialog chat={renaming} conv={conv} onClose={() => setRenaming(null)} />}
      {protectedOpen && <Protected onClose={() => setProtectedOpen(false)} />}
    </PanelPropsCtx.Provider>
  )
}
