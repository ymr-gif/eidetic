import { useCallback, useEffect, useRef, useState } from 'react'
import Icon from '../../ui/Icon.jsx'
import Popover, { Item } from '../../ui/Popover.jsx'
import ModelMenu, { ROLE_KEYS, roleName } from './ModelMenu.jsx'
import ComparePicker from './ComparePicker.jsx'

const PICTURE_MAX_B64 = 2_097_152

export default function Composer({
  conv, files, catalog, modelParams: mp, voice, send,
  picture, setPicture, chosen, down, locked, onPickModel, onOpenModels, onPickFiles, onError,
}) {
  const [menu, setMenu] = useState(null)
  const [comparing, setComparing] = useState(false)
  const close = useCallback(() => setMenu(null), [])
  const pictureRef = useRef(null)
  const uploadRef = useRef(null)
  const boxRef = useRef(null)
  const { input, setInput, loading, activeConvId } = conv

  useEffect(() => {
    const el = boxRef.current
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`
  }, [input])

  const toggle = type => e => {
    const anchor = e.currentTarget
    setMenu(m => m?.type === type ? null : { type, anchor })
  }
  const run = f => () => { close(); f() }

  function pickPicture(e) {
    const f = e.target.files?.[0]
    e.target.value = ''
    if (!f) return
    if (!f.type.startsWith('image/')) { onError('That file is not a picture'); return }
    const reader = new FileReader()
    reader.onerror = () => onError('Could not read that picture')
    reader.onload = () => {
      const b64 = String(reader.result).split(',')[1] || ''
      if (b64.length > PICTURE_MAX_B64) { onError('That picture is too big. The limit is 1.5 MB.'); return }
      setPicture({ name: f.name, mime: f.type, b64 })
    }
    reader.readAsDataURL(f)
  }

  function upload(e) {
    if (!e.target.files?.[0]) return
    files.uploadFile(e)
    onPickFiles()
  }

  function keyDown(e) {
    if (e.key !== 'Enter' || e.shiftKey || e.nativeEvent.isComposing) return
    e.preventDefault()
    if (!loading && input.trim()) e.currentTarget.form.requestSubmit()
  }

  const canTalk = voice && (voice.voiceAvailable === true || voice.voiceAvailable === null)
  const modelText = mp.compareMode ? `Compare ${mp.compareModels?.length || 3}`
    : chosen === 'auto' ? 'Auto'
    : ROLE_KEYS.includes(chosen) ? roleName(catalog, chosen)
    : catalog.labelFor?.(chosen) || chosen

  return (
    <>
      <form id="box" onSubmit={send}>
        <div id="atts">
          {files.attachedFiles.map(f => (
            <button type="button" key={f.id} className="chip" title="Remove from this chat" aria-label={`Remove ${f.filename} from this chat`} onClick={() => files.detachFile(f.id)}>
              {f.filename} <span aria-hidden="true">×</span>
            </button>
          ))}
          {picture && (
            <button type="button" className="chip" title="Remove picture" aria-label={`Remove picture ${picture.name}`} onClick={() => setPicture(null)}>
              Picture: {picture.name}{mp.compareMode ? ' (not sent in compare mode)' : ''} <span aria-hidden="true">×</span>
            </button>
          )}
        </div>
        <input ref={pictureRef} type="file" accept="image/*" onChange={pickPicture} hidden aria-label="Picture file" />
        <input ref={uploadRef} type="file" onChange={upload} hidden aria-label="File to upload" />
        <textarea id="ta" ref={boxRef} rows={1} value={input} onChange={e => setInput(e.target.value)} onKeyDown={keyDown}
          aria-label="Your message" placeholder={mp.compareMode ? 'Ask all the chosen models' : 'Ask anything'} />
        <div className="row" id="tools">
          <button type="button" className="ib" aria-label="Attach" title="Attach a picture or file" aria-haspopup="dialog" onClick={toggle('clip')}><Icon name="clip" /></button>
          <span className="grow" />
          <button type="button" id="modelBtn" aria-haspopup="dialog" title={modelText} onClick={toggle('model')}>{modelText} <span aria-hidden="true">▾</span></button>
          {canTalk && (
            <button type="button" className={voice.recording || voice.transcribing ? 'line' : 'ib'} disabled={voice.transcribing}
              aria-label={voice.recording ? 'Stop recording' : 'Record a message'} title={voice.recording ? 'Stop recording' : 'Record a message'}
              onClick={voice.recording ? voice.stopRecording : voice.startRecording}>
              {voice.transcribing ? 'Working' : voice.recording ? 'Stop' : <Icon name="mic" />}
            </button>
          )}
          <button type="submit" className="btn" disabled={loading || !input.trim()}>{loading ? 'Answering' : mp.compareMode ? 'Compare' : 'Send'}</button>
        </div>
      </form>
      {menu?.type === 'clip' && (
        <Popover anchor={menu.anchor} onClose={close} label="Attach" alignStart>
          <Item disabled={mp.compareMode || loading} onClick={run(() => pictureRef.current.click())}>Add a picture to this message</Item>
          <Item onClick={run(onPickFiles)}>Pick from Files</Item>
          <Item onClick={run(() => uploadRef.current.click())}>Upload a file to Files</Item>
          {mp.compareMode && <p className="sm" style={{ margin: '4px 10px' }}>Pictures do not work in compare mode.</p>}
          {!activeConvId && <p className="sm" style={{ margin: '4px 10px' }}>Send a first message, then add files to the chat from Files.</p>}
        </Popover>
      )}
      {menu?.type === 'model' && (
        <Popover anchor={menu.anchor} onClose={close} label="Model">
          <ModelMenu chosen={chosen} down={down} locked={locked} modelParams={mp} catalog={catalog}
            onPick={id => { mp.setCompareMode(false); onPickModel(id) }}
            onModels={run(onOpenModels)} onCompare={run(() => setComparing(true))} />
        </Popover>
      )}
      {comparing && (
        <ComparePicker catalog={catalog} compareModels={mp.compareModels} setCompareModels={mp.setCompareModels}
          setCompareMode={mp.setCompareMode} onClose={() => setComparing(false)} />
      )}
    </>
  )
}
