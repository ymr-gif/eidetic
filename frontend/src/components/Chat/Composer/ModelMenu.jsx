import { useState } from 'react'
import { Item } from '../../ui/Popover.jsx'
import ParamSlider from '../../ParamSlider.jsx'
import { ROLE_SUBLABELS } from '../../../lib/chatConstants.js'

export const ROLE_KEYS = ['llama', 'coder', 'reasoning']

export function roleName(catalog, k) {
  const label = catalog.roleModels?.[k]?.label || k
  return catalog.roleCollides?.[k] ? `${label} · ${ROLE_SUBLABELS[k]}` : label
}

export default function ModelMenu({ chosen, down, locked, modelParams: mp, catalog, onPick, onModels, onCompare }) {
  const [tune, setTune] = useState(false)
  const option = (id, title, note, onClick) => {
    const on = !mp.compareMode && chosen === id
    return (
      <Item key={id} aria-pressed={on} onClick={onClick} right={on ? <span aria-hidden="true">✓</span> : null}>
        {title}{note && <><br /><span className="sm">{note}</span></>}
      </Item>
    )
  }
  const other = chosen !== 'auto' && !ROLE_KEYS.includes(chosen)
  return (
    <>
      {locked && <p className="sm" style={{ margin: '6px 10px' }}>This chat has a fixed model. Choosing here changes it.</p>}
      {option('auto', 'Auto', 'Picks the model that fits each message', () => onPick('auto'))}
      {ROLE_KEYS.map(k => option(k, roleName(catalog, k), catalog.roleCollides?.[k] ? '' : ROLE_SUBLABELS[k], () => { mp.setCompareMode(false); mp.setSelectedModel(k) }))}
      {other && option(chosen, catalog.labelFor?.(chosen) || chosen, down ? 'Not answering, Auto answers' : 'Chosen from all models', () => {})}
      <hr />
      <Item onClick={onModels}>All models</Item>
      <Item onClick={onCompare}>{mp.compareMode ? 'Change what is compared' : 'Compare'}</Item>
      {mp.compareMode && <Item onClick={() => mp.setCompareMode(false)}>Stop comparing</Item>}
      <Item aria-expanded={tune} onClick={() => setTune(!tune)}>Fine-tune</Item>
      {tune && (
        <div className="tune">
          <ParamSlider label="Temperature (variety)" enabled={mp.tempEnabled} onToggle={mp.setTempEnabled}
            value={mp.temperature} onChange={mp.setTemperature} min={0} max={2} step={0.05} fmt={v => v.toFixed(2)} />
          <ParamSlider label="Max tokens (length)" enabled={mp.tokensEnabled} onToggle={mp.setTokensEnabled}
            value={mp.maxTokens} onChange={mp.setMaxTokens} min={256} max={4096} step={256} fmt={v => v} />
          <ParamSlider label="Top-p (word choice)" enabled={mp.topPEnabled} onToggle={mp.setTopPEnabled}
            value={mp.topP} onChange={mp.setTopP} min={0} max={1} step={0.05} fmt={v => v.toFixed(2)} />
        </div>
      )}
    </>
  )
}
