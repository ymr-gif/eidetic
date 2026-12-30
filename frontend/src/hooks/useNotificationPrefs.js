import { useState, useEffect, useCallback } from 'react'
import { apiCall } from '../lib/api.js'

// The backend mounts this router under its own /api prefix and the proxy strips one /api,
// so the browser has to send two.
const BASE = '/api/api/notifications'

function urlBase64ToUint8Array(base64) {
  const padded = base64.replace(/[-_]/g, c => (c === '-' ? '+' : '/')) + '='.repeat((4 - base64.length % 4) % 4)
  return Uint8Array.from(atob(padded), c => c.charCodeAt(0))
}

export default function useNotificationPrefs(token) {
  const [prefs, setPrefs] = useState(null)
  const [prefsLoading, setPrefsLoading] = useState(true)
  const [vapidPublicKey, setVapidPublicKey] = useState(null)
  const [pushSupported, setPushSupported] = useState(false)
  const [pushSubscribed, setPushSubscribed] = useState(false)
  const [prefsError, setPrefsError] = useState('')

  // detect push support + register SW
  useEffect(() => {
    if (!('PushManager' in window) || !('serviceWorker' in navigator)) {
      setPushSupported(false)
      return
    }
    setPushSupported(true)
    navigator.serviceWorker.register('/sw.js').catch(() => {})
  }, [])

  // fetch prefs + vapid key on mount
  const load = useCallback(async () => {
    setPrefsLoading(true)
    const r = await apiCall(token, 'GET', `${BASE}/preferences`)
    if (r.ok) {
      setPrefs(r.data)
      setPushSubscribed(r.data.push_enabled === true)
    } else setPrefsError(r.error)

    const key = await apiCall(null, 'GET', `${BASE}/vapid-public-key`)
    if (key.ok) setVapidPublicKey(key.data?.public_key || null)

    setPrefsLoading(false)
  }, [token])

  useEffect(() => { load() }, [load])

  async function updatePrefs(partial) {
    const before = prefs
    setPrefsError('')
    setPrefs(p => p ? { ...p, ...partial } : p)
    const r = await apiCall(token, 'PATCH', `${BASE}/preferences`, partial)
    if (!r.ok) { setPrefs(before); setPrefsError(r.error) }
    return r
  }

  async function subscribePush() {
    if (!vapidPublicKey || !pushSupported) return
    try {
      const reg = await navigator.serviceWorker.ready
      let sub = await reg.pushManager.getSubscription()
      if (!sub) {
        sub = await reg.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: urlBase64ToUint8Array(vapidPublicKey),
        })
      }
      const body = sub.toJSON()
      const r = await apiCall(token, 'POST', `${BASE}/push/subscribe`,
        { endpoint: body.endpoint, p256dh: body.keys.p256dh, auth: body.keys.auth })
      if (!r.ok) { setPrefsError(r.error); return }
      setPushSubscribed(true)
      await updatePrefs({ push_enabled: true })
    } catch (e) { setPrefsError(`Push could not be turned on: ${e.message}`) }
  }

  async function unsubscribePush() {
    try {
      const reg = await navigator.serviceWorker.ready
      const sub = await reg.pushManager.getSubscription()
      if (sub) await sub.unsubscribe()
    } catch { /* ignore */ }
    setPushSubscribed(false)
    await updatePrefs({ push_enabled: false })
  }

  async function togglePref(key) {
    if (key === 'push_enabled') {
      if (pushSubscribed) {
        await unsubscribePush()
      } else {
        if (Notification.permission === 'denied') { setPrefsError('Notifications are blocked for this site in the browser'); return }
        if (Notification.permission === 'default') {
          const result = await Notification.requestPermission()
          if (result !== 'granted') { setPrefsError('Notifications were not allowed'); return }
        }
        await subscribePush()
      }
      return
    }
    const current = prefs?.[key]
    if (current === undefined) return
    await updatePrefs({ [key]: !current })
  }

  return {
    prefs, prefsLoading, prefsError, vapidPublicKey, pushSupported, pushSubscribed,
    togglePref, updatePrefs,
  }
}
