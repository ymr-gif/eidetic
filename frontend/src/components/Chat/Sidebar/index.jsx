import { useCallback, useState } from 'react'
import Icon from '../../ui/Icon.jsx'
import Popover, { Item } from '../../ui/Popover.jsx'
import { ChatItems } from '../ChatActions.jsx'

function dayOf(iso) {
  if (!iso) return 'Today'
  const d = new Date(iso), now = new Date()
  const start = x => new Date(x.getFullYear(), x.getMonth(), x.getDate())
  const days = Math.round((start(now) - start(d)) / 864e5)
  if (days <= 0) return 'Today'
  if (days === 1) return 'Yesterday'
  if (days < 7) return d.toLocaleDateString('en-US', { weekday: 'long' })
  return 'Earlier'
}

export default function Sidebar({ conv, username, fileCount, filesOpen, onOpen, onNew, onSearch, onFiles, onRename, onSettings, onProtected, onSignOut, onClose }) {
  const [menu, setMenu] = useState(null)
  const close = useCallback(() => setMenu(null), [])
  const toggle = (type, chat) => e => {
    const anchor = e.currentTarget
    setMenu(m => m && m.anchor === anchor ? null : { type, chat, anchor })
  }
  const run = f => () => { close(); f() }
  const name = !username ? 'Account' : username.startsWith('demo_') ? 'Demo guest' : username
  const rows = []
  let day = ''
  for (const c of conv.conversations) {
    const d = dayOf(c.updated_at)
    if (d !== day) { day = d; rows.push(<li key={`day-${d}-${c.id}`} className="day">{d}</li>) }
    const on = c.id === conv.activeConvId
    rows.push(
      <li key={c.id} className={on ? 'on' : ''}>
        <button type="button" title={c.title} aria-current={on ? 'page' : undefined} onClick={() => onOpen(c.id)}>
          {c.locked_model && <span title="This chat has a fixed model" aria-label="Fixed model" role="img"><Icon name="lock" /></span>} {c.title || 'Untitled chat'}
        </button>
        <button type="button" className="ib" aria-label={`Actions for ${c.title}`} title="Chat actions" aria-haspopup="dialog" onClick={toggle('chat', c)}><Icon name="more" /></button>
      </li>,
    )
  }

  return (
    <nav className="side" id="side" aria-label="Chats and menu" tabIndex={-1}>
      <div className="top">
        <span className="name">Eidetic</span>
        <button type="button" className="ib back" aria-label="Back to the chat" title="Back to the chat" onClick={onClose}><Icon name="back" /></button>
      </div>
      <button type="button" className="nav" onClick={onNew}><Icon name="plus" /><span>New chat</span></button>
      <button type="button" className="nav" onClick={onSearch} aria-haspopup="dialog"><Icon name="search" /><span>Search</span><span className="k sm kbd">Ctrl K</span></button>
      <button type="button" className="nav" onClick={onFiles} aria-haspopup="dialog" aria-expanded={filesOpen}><Icon name="file" /><span>Files</span><span className="k sm">{fileCount || ''}</span></button>
      <ul id="chats">
        {rows.length ? rows : <li className="sm" style={{ padding: 8 }}>No chats yet. Start one with New chat.</li>}
      </ul>
      <button type="button" className="nav" id="accountBtn" aria-haspopup="dialog" onClick={toggle('account')}>
        <span className="grow wrap">{name}</span><Icon name="down" />
      </button>
      {menu?.type === 'chat' && (
        <Popover anchor={menu.anchor} onClose={close} label="Chat actions">
          <ChatItems chat={menu.chat} conv={conv} onRename={onRename} close={close} />
        </Popover>
      )}
      {menu?.type === 'account' && (
        <Popover anchor={menu.anchor} onClose={close} label="Account" alignStart>
          <Item onClick={run(onSettings)}>Settings</Item>
          <Item onClick={run(onProtected)}>How this chat is protected</Item>
          <Item onClick={run(onSignOut)}>Sign out</Item>
        </Popover>
      )}
    </nav>
  )
}
