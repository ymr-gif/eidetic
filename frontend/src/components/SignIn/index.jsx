import { useState } from 'react'
import { apiCall, errorText } from '../../lib/api.js'

const WRONG = 'That name and password do not match. Check both and try again.'
const plain = { autoCapitalize: 'none', autoCorrect: 'off', spellCheck: false }

export default function SignIn({ notice, onToken }) {
  const [error, setError] = useState('')
  const [showPw, setShowPw] = useState(false)
  const [mode, setMode] = useState('login') // or 'register'
  const [busy, setBusy] = useState(false)
  const register = mode === 'register'

  async function signIn(fd) {
    try {
      const res = await fetch('/api/auth/token', {
        method: 'POST',
        body: new URLSearchParams({ username: fd.get('username'), password: fd.get('password') }),
      })
      if (!res.ok) {
        const data = await res.json().catch(() => null)
        setError(res.status === 401 ? WRONG : errorText(res.status, data))
        return
      }
      const { access_token } = await res.json()
      onToken(access_token)
    } catch {
      setError('Could not reach the server.')
    }
  }

  async function submit(e) {
    e.preventDefault()
    if (busy) return
    const fd = new FormData(e.target)
    if (!fd.get('username').trim() || !fd.get('password')) { setError('Type your name and password.'); return }
    setBusy(true); setError('')
    if (register) {
      const invite = (fd.get('invite_token') || '').trim()
      const res = await apiCall('', 'POST', '/api/auth/register', {
        username: fd.get('username').trim(), password: fd.get('password'),
        ...(invite ? { invite_token: invite } : {}),
      })
      if (res.ok) await signIn(fd)
      else setError(res.error)
    } else await signIn(fd)
    setBusy(false)
  }

  const shown = error || notice
  return (
    <main id="sign">
      <form id="signf" onSubmit={submit} noValidate>
        <div className="name">Eidetic</div>
        <p className="q" style={{ margin:'14px 0 24px' }}>A chat that remembers what you tell it, and shows you <span className="hl">what it remembers</span>.</p>
        <h2 style={{ marginBottom:14 }}>{register ? 'Create an account' : 'Sign in'}</h2>
        {shown && <p className="bad" role="alert">{shown}</p>}
        <label className="f"><span>Name</span>
          <input name="username" type="text" required {...plain} autoComplete="username" />
        </label>
        <label className="f"><span>Password</span>
          <span className="row" style={{ flexWrap:'nowrap', margin:0 }}>
            <input name="password" type={showPw ? 'text' : 'password'} required className="grow" {...plain}
              autoComplete={register ? 'new-password' : 'current-password'} />
            <button type="button" className="text" aria-pressed={showPw} onClick={() => setShowPw(v => !v)}>{showPw ? 'Hide' : 'Show'}</button>
          </span>
        </label>
        {register && (
          <label className="f"><span>Invite code (if you have one)</span>
            <input name="invite_token" type="text" {...plain} autoComplete="off" />
          </label>
        )}
        <button type="submit" className="btn" disabled={busy} style={{ width:'100%' }}>
          {register ? (busy ? 'Creating…' : 'Create account') : (busy ? 'Signing in…' : 'Sign in')}
        </button>
        <p style={{ marginTop:12 }}>
          <button type="button" className="text" onClick={() => { setMode(register ? 'login' : 'register'); setError('') }}>
            {register ? 'Back to sign in' : 'Create account'}
          </button>
        </p>
        {!register && <p className="sm">To try the demo, sign in with name <b>demo</b> and password <b>eidetic-demo</b>.</p>}
      </form>
    </main>
  )
}
