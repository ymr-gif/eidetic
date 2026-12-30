import { useState } from 'react'
import Chat from './components/Chat'
import SignIn from './components/SignIn'

function NotFound() {
  return (
    <main id="sign">
      <div style={{ maxWidth:420 }}>
        <div className="name">Eidetic</div>
        <h1 style={{ margin:'26px 0 8px' }}>There is no page at this address</h1>
        <p className="q">The link may be old or mistyped.</p>
        <p><a href="/">Back to Eidetic</a></p>
      </div>
    </main>
  )
}

export default function App() {
  const [token, setToken] = useState(localStorage.getItem('nim_token') || '')
  const [notice, setNotice] = useState('')

  if (!['/', '/demo', '/demo/'].includes(window.location.pathname)) return <NotFound />

  function handleToken(t) {
    localStorage.removeItem('nim_active_conv')   // may be the last visitor's chat
    localStorage.setItem('nim_token', t)
    setNotice('')
    setToken(t)
  }

  function handleLogout() {
    localStorage.removeItem('nim_token')
    localStorage.removeItem('nim_active_conv')
    setNotice('')
    setToken('')
  }

  // the server no longer accepts this sign-in
  function handleSignedOut() {
    handleLogout()
    setNotice('You were signed out. Demo accounts are cleared after 2 hours without use.')
  }

  if (!token) return <SignIn notice={notice} onToken={handleToken} />
  return <Chat token={token} onLogout={handleLogout} onSignedOut={handleSignedOut} />
}
