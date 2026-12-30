import { useEffect, useRef } from 'react'
import Dialog from '../../ui/Dialog.jsx'
import { usePanelProps } from '../PanelPropsContext.js'
import AccountPanel from '../AccountPanel'
import UsagePanel from '../UsagePanel'
import ToolLogPanel from '../ToolLogPanel'
import AutomationsPanel from '../AutomationsPanel'
import IntegrationsPanel from '../IntegrationsPanel'
import InvitePanel from '../InvitePanel'
import ModelCatalogPanel from '../ModelCatalogPanel'
import UsersPanel from '../UsersPanel'
import AuditPanel from '../AuditPanel'
import EnvPanel from '../EnvPanel'
import SystemPanel from '../SystemPanel'
import ChatSettings from './ChatSettings.jsx'
import { Look, Notifications } from './Look.jsx'

const TABS = [['account', 'Account'], ['look', 'Look'], ['notif', 'Notifications'], ['usage', 'Usage'], ['auto', 'Automations'], ['apps', 'Connected apps'], ['chat', 'This chat']]
const ADMIN = [['invites', 'Invites'], ['amodels', 'Models'], ['people', 'People'], ['log', 'Activity log'], ['server', 'Server settings'], ['system', 'System']]

export default function SettingsDialog({ tab, setTab, userRole, ttft }) {
  const p = usePanelProps()
  const open = p.settings.settingsOpen
  const nav = useRef(null)
  const admin = userRole === 'admin'
  const shown = !admin && ADMIN.some(([k]) => k === tab) ? 'account' : tab

  // some panels load when their own flag turns on
  useEffect(() => {
    const flags = [
      [p.usage.setUsageOpen, 'usage'], [p.toolLog.setToolLogOpen, 'usage'], [p.auto.setAutoOpen, 'auto'],
      [p.integ.setIntegOpen, 'apps'], [p.admin.setInviteOpen, 'invites'], [p.adminModels.setModelsOpen, 'amodels'],
    ]
    flags.forEach(([set, key]) => set(open && shown === key))
  }, [open, shown])

  useEffect(() => {
    if (open) nav.current?.querySelector('[aria-current="true"]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  }, [open, shown])

  if (!open) return null
  const button = ([key, label]) => (
    <button key={key} type="button" aria-current={shown === key ? 'true' : undefined} onClick={() => setTab(key)}>{label}</button>
  )
  return (
    <Dialog title="Settings" size="wide" onClose={() => p.settings.setSettingsOpen(false)}>
      <div className="set">
        <nav ref={nav} aria-label="Settings sections">
          {TABS.map(button)}
          {admin && <span className="sm navhead">Admin</span>}
          {admin && ADMIN.map(button)}
        </nav>
        <div className="pb" key={shown}>
          {shown === 'account' && <AccountPanel userRole={userRole} />}
          {shown === 'look' && <Look />}
          {shown === 'notif' && <Notifications />}
          {shown === 'usage' && <>
            {ttft != null && <p className="sm">Last answer in this window: first words after {ttft < 1000 ? `${Math.round(ttft)} ms` : `${(ttft / 1000).toFixed(1)} s`}.</p>}
            <UsagePanel />
            <ToolLogPanel />
          </>}
          {shown === 'auto' && <AutomationsPanel />}
          {shown === 'apps' && <IntegrationsPanel />}
          {shown === 'chat' && <ChatSettings userRole={userRole} />}
          {shown === 'invites' && <InvitePanel />}
          {shown === 'amodels' && <ModelCatalogPanel />}
          {shown === 'people' && <UsersPanel />}
          {shown === 'log' && <AuditPanel />}
          {shown === 'server' && <EnvPanel />}
          {shown === 'system' && <SystemPanel />}
        </div>
      </div>
    </Dialog>
  )
}
