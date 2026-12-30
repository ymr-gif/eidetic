import { useCallback, useState } from 'react'
import Icon from '../../ui/Icon.jsx'
import Popover, { Item } from '../../ui/Popover.jsx'
import { ChatItems } from '../ChatActions.jsx'

export default function Head({ conv, factCount, unread, memOpen, onMemory, onMenu, onRename, onSettings, onProtected }) {
  const [anchor, setAnchor] = useState(null)
  const close = useCallback(() => setAnchor(null), [])
  const chat = conv.conversations.find(c => c.id === conv.activeConvId)
  const run = f => () => { close(); f() }
  return (
    <div id="head">
      <button type="button" id="menuBtn" className="ib" aria-label="Chats and menu" title="Chats and menu" onClick={onMenu}><Icon name="menu" /></button>
      <h2 className="grow">{chat ? chat.title : 'New chat'}</h2>
      <button type="button" id="memBtn" className="line" aria-expanded={memOpen} onClick={onMemory}>
        Memory{factCount > 0 && <span className="count"> {factCount}</span>}
        {unread > 0 && <span className="dot" role="img" aria-label={`${unread} new insight${unread > 1 ? 's' : ''}`} />}
      </button>
      <button type="button" id="moreBtn" className="ib" aria-label="More" title="More" aria-haspopup="dialog"
        onClick={e => { const a = e.currentTarget; setAnchor(v => v ? null : a) }}><Icon name="more" /></button>
      {anchor && (
        <Popover anchor={anchor} onClose={close} label="More">
          {chat && <><ChatItems chat={chat} conv={conv} onRename={onRename} close={close} /><hr /></>}
          <Item onClick={run(onProtected)}>How this chat is protected</Item>
          <Item onClick={run(onSettings)}>Settings</Item>
        </Popover>
      )}
    </div>
  )
}
