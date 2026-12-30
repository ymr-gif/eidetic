import { useState } from 'react'
import { usePanelProps } from '../PanelPropsContext.js'
import Popover, { Item } from '../../ui/Popover.jsx'
import { count } from './factLines.js'

export default function Menu({ anchor, onClose, onOpen }) {
  const { mem, importRef } = usePanelProps()
  const [more, setMore] = useState(false)
  const { facts, words } = count(mem.memData)
  const run = f => () => { onClose(); f() }

  return (
    <>
      <Popover anchor={anchor} onClose={onClose} label="Memory actions">
        <Item onClick={() => onOpen('history')}>What changed</Item>
        <Item onClick={() => onOpen('text')}>Edit as text</Item>
        <Item onClick={run(mem.exportMemory)}>Export</Item>
        <Item onClick={() => setMore(m => !m)} aria-expanded={more}>{more ? 'Less' : 'More'}</Item>
        {more && (
          <>
            <Item onClick={() => importRef.current?.click()}>Import</Item>
            <Item onClick={run(mem.scanConflicts)} disabled={!!mem.memBusy}>Check for conflicts</Item>
            <Item onClick={run(mem.compactMemory)} disabled={!!mem.memBusy}>Tidy up</Item>
            <Item onClick={run(mem.decayMemory)} disabled={!!mem.memBusy}>Fade unused facts</Item>
            <Item onClick={run(() => mem.pollMemory(true))}>Refresh</Item>
          </>
        )}
        <hr />
        <p className="sm menu-foot">{facts ? `${facts} fact${facts > 1 ? 's' : ''}, ${words} words` : 'Empty'}</p>
        <input ref={importRef} type="file" accept=".json" hidden onChange={e => { onClose(); mem.handleImport(e) }} />
      </Popover>
    </>
  )
}
