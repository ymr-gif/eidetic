import { useEffect, useState } from 'react'
import { onLook, savedLook, setLook } from '../../../lib/look.js'
import { usePanelProps } from '../PanelPropsContext.js'

export function Look() {
  const [look, set] = useState(savedLook)
  useEffect(() => onLook(set), [])
  return (
    <>
      <h3>Look</h3>
      <div className="seg">
        {[['light', 'Light'], ['dark', 'Dark'], ['', 'Same as device']].map(([v, label]) => (
          <button key={v} type="button" aria-pressed={look === v} onClick={() => setLook(v)}>{label}</button>
        ))}
      </div>
      <p className="sm">Shared with the Eidetic main page.</p>
    </>
  )
}

const LABELS = {
  email_digest: 'Email a digest of what happened',
  email_scheduled: 'Email the results of automations',
  email_insights: 'Email new insights',
  push_enabled: 'Push notifications in this browser',
}

export function Notifications() {
  const { prefs, prefsLoading, prefsError, vapidPublicKey, pushSupported, togglePref } = usePanelProps().notificationPrefs
  if (prefsLoading) return <p className="sm">Loading...</p>
  return (
    <>
      <h3>Notifications</h3>
      {!prefs && <p role="status">Could not load the notification settings.</p>}
      {prefs && Object.entries(LABELS).map(([key, label]) => {
        const off = key === 'push_enabled' && (!vapidPublicKey || !pushSupported)
        return (
          <label key={key} className="li">
            <input type="checkbox" checked={!!prefs[key]} disabled={off} onChange={() => togglePref(key)} />
            <span className="grow">{label}{off && <span className="sm"> (not available here)</span>}</span>
          </label>
        )
      })}
      {prefsError && <p role="status">{prefsError}</p>}
    </>
  )
}
