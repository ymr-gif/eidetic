import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App.jsx'
import { startLook } from './lib/look.js'
import './styles/base.css'
import './styles/shell.css'
import './styles/chat.css'
import './styles/dialogs.css'
import './styles/sign.css'
import './styles/md.css'
import './styles/app.css'
import './styles/phone.css'

startLook()

ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
)
