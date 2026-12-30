import { useEffect, useState } from 'react'
import { checkedText } from '../../../lib/modelList.js'
import s, { NOMINAL, ALERT, AMBER, FG4, INFOBLUE } from '../../../lib/chatStyles.js'

const STATUS_COLOR = {
  live: NOMINAL,
  not_found: ALERT,
  gone: ALERT,
  delisted: ALERT,
  timeout: AMBER,
  error: AMBER,
}

// definitive-down: the model has no path back without a rescan proving it live
// again — de-emphasise the enable toggle so it doesn't read as an inviting action.
const DOWN_STATUSES = new Set(['not_found', 'gone', 'delisted'])

export default function CatalogRow({ row, onSave, onVerify, saving }) {
  const [priceIn, setPriceIn] = useState(row.price_in ?? '')
  const [priceOut, setPriceOut] = useState(row.price_out ?? '')
  const [contextWindow, setContextWindow] = useState(row.context_window ?? '')
  const [label, setLabel] = useState(row.label ?? '')
  const [minTokens, setMinTokens] = useState(row.min_max_tokens ?? '')
  const [extras, setExtras] = useState(row.request_extras ? JSON.stringify(row.request_extras) : '')
  const [err, setErr] = useState('')
  const [checking, setChecking] = useState(false)

  // resync local edit buffers after an external row update (e.g. this row's own successful save)
  useEffect(() => {
    setPriceIn(row.price_in ?? ''); setPriceOut(row.price_out ?? ''); setContextWindow(row.context_window ?? '')
  }, [row.price_in, row.price_out, row.context_window])
  useEffect(() => {
    setLabel(row.label ?? ''); setMinTokens(row.min_max_tokens ?? '')
    setExtras(row.request_extras ? JSON.stringify(row.request_extras) : '')
  }, [row.label, row.min_max_tokens, row.request_extras])

  async function commitPrice() {
    const inVal = priceIn === '' ? null : Number(priceIn)
    const outVal = priceOut === '' ? null : Number(priceOut)
    if (inVal === (row.price_in ?? null) && outVal === (row.price_out ?? null)) return
    // backend 400s if only one of the pair is given — always send both together.
    const res = await onSave(row.id, { price_in: inVal, price_out: outVal })
    setErr(res.ok ? '' : res.error)
  }

  async function commitContextWindow() {
    const val = contextWindow === '' ? null : Number(contextWindow)
    if (val === (row.context_window ?? null)) return
    const res = await onSave(row.id, { context_window: val })
    setErr(res.ok ? '' : res.error)
  }

  async function commitLabel() {
    const val = label.trim()
    if (val === (row.label ?? '')) return
    const res = await onSave(row.id, { label: val || null })
    setErr(res.ok ? '' : res.error)
  }

  async function commitMinTokens() {
    const val = minTokens === '' ? null : Number(minTokens)
    if (val === (row.min_max_tokens ?? null)) return
    const res = await onSave(row.id, { min_max_tokens: val })
    setErr(res.ok ? '' : res.error)
  }

  async function commitExtras() {
    const text = extras.trim()
    let val = null
    if (text) {
      try { val = JSON.parse(text) } catch { setErr('Extras must be valid JSON, like {"reasoning_effort": "low"}'); return }
      if (typeof val !== 'object' || val === null || Array.isArray(val)) { setErr('Extras must be a JSON object'); return }
    }
    if (JSON.stringify(val) === JSON.stringify(row.request_extras ?? null)) { setErr(''); return }
    const res = await onSave(row.id, { request_extras: val })
    setErr(res.ok ? '' : res.error)
  }

  async function toggleEnabled() {
    const res = await onSave(row.id, { enabled: !row.enabled })
    setErr(res.ok ? '' : res.error)
  }

  async function verify() {
    setChecking(true); setErr('')
    const res = await onVerify(row.id)
    setChecking(false)
    setErr(res.ok ? (res.data?.error || '') : res.error)
  }

  const statusColor = STATUS_COLOR[row.status] || FG4
  const isDown = DOWN_STATUSES.has(row.status)

  return (
    <div style={s.modelRow}>
      <div style={{ ...s.modelRowTop, flexWrap:'wrap' }}>
        <div style={{ ...s.modelIdentity, flex:'1 1 100px' }}>
          <span style={s.modelLabelText}>{row.label || row.id}</span>
          <span style={s.modelIdText}>{row.id}</span>
        </div>
        <div style={{ ...s.modelBadgeRow, flexShrink:1, flexWrap:'wrap' }}>
          {row.role && <span style={{ ...s.statusBadge, color: INFOBLUE, borderColor: INFOBLUE }}>{row.role}</span>}
          <span style={{ ...s.statusBadge, color: statusColor, borderColor: statusColor }}>{row.status}</span>
          <button
            onClick={toggleEnabled}
            disabled={saving || row.is_role_model}
            aria-pressed={!!row.enabled} aria-label={`Show ${row.label || row.id} to people`}
            title={row.is_role_model ? 'Auto uses this model, so it cannot be hidden'
              : row.enabled ? 'People can choose this model while it answers. Press to hide it.'
              : isDown ? 'Hidden, and not answering now. Press to show it once it answers.'
              : 'Hidden from people. Press to show it.'}
            style={row.enabled ? s.toggleOn : isDown ? s.toggleOffMuted : s.toggleOff}>
            {row.enabled ? 'SHOWN' : 'HIDDEN'}
          </button>
        </div>
      </div>

      <div style={s.modelMetaRow}>
        <span title={row.last_checked ? new Date(row.last_checked).toLocaleString() : ''}>{checkedText(row.last_checked)}</span>
        {row.latency_ms != null && <span>{row.latency_ms}ms</span>}
        {row.fail_count > 0 && <span style={{ color: AMBER }}>{row.fail_count} fail</span>}
        {row.reasoning && <span style={{ color: AMBER }}>reasoning leak risk</span>}
      </div>

      {/* Only a backend that can verify models sends these fields. */}
      {'tool_ok' in row && (
        <div style={{ ...s.modelMetaRow, alignItems:'center' }}>
          <button onClick={verify} disabled={saving} style={s.actionBtn}>{checking ? 'Verifying…' : 'Verify'}</button>
          {!row.verified_at && <span>not verified yet</span>}
          {row.verified_at && <span>verified {new Date(row.verified_at).toLocaleString()}</span>}
          {row.ttfb_ms != null && <span>first word {row.ttfb_ms}ms</span>}
          {row.ttfb_fail_reason && <span style={{ color: AMBER }}>no first word: {row.ttfb_fail_reason}</span>}
          {row.tool_ok != null && <span style={row.tool_ok ? undefined : { color: AMBER }}>tools {row.tool_ok ? 'OK' : 'failed'}</span>}
          {row.reasoning_leak && <span style={{ color: AMBER }}>shows its reasoning</span>}
        </div>
      )}

      <div style={s.modelEditRow}>
        <div style={s.modelEditField}>
          <span style={s.modelEditLabel}>IN $/1M</span>
          <input type="number" step="0.01" min="0" max="100" aria-label="Price in, per million tokens" value={priceIn}
            onChange={e => setPriceIn(e.target.value)} onBlur={commitPrice} style={s.numInput} />
        </div>
        <div style={s.modelEditField}>
          <span style={s.modelEditLabel}>OUT $/1M</span>
          <input type="number" step="0.01" min="0" max="100" aria-label="Price out, per million tokens" value={priceOut}
            onChange={e => setPriceOut(e.target.value)} onBlur={commitPrice} style={s.numInput} />
        </div>
        <div style={s.modelEditField}>
          <span style={s.modelEditLabel}>CTX</span>
          <input type="number" step="1024" min="0" aria-label="Context size" value={contextWindow}
            onChange={e => setContextWindow(e.target.value)} onBlur={commitContextWindow} style={{ ...s.numInput, width:'72px' }} />
        </div>
      </div>
      <div style={{ ...s.modelEditRow, flexWrap:'wrap' }}>
        <div style={{ ...s.modelEditField, maxWidth:'100%' }}>
          <span style={s.modelEditLabel}>LABEL</span>
          <input aria-label="Label" value={label} onChange={e => setLabel(e.target.value)} onBlur={commitLabel} style={{ ...s.numInput, width:'110px', minWidth:0 }} />
        </div>
        <div style={s.modelEditField}>
          <span style={s.modelEditLabel}>MIN TOK</span>
          <input type="number" min="1" max="4096" aria-label="Minimum tokens" value={minTokens}
            onChange={e => setMinTokens(e.target.value)} onBlur={commitMinTokens} style={s.numInput} />
        </div>
        <div style={{ ...s.modelEditField, maxWidth:'100%' }}>
          <span style={s.modelEditLabel}>EXTRAS (JSON)</span>
          <input aria-label="Extra settings (JSON)" value={extras} onChange={e => setExtras(e.target.value)} onBlur={commitExtras} placeholder="{}" style={{ ...s.numInput, width:'130px', minWidth:0 }} />
        </div>
      </div>
      {err && <div style={{ fontSize:'14px', color:ALERT, marginTop:'0.3rem' }}>{err}</div>}
    </div>
  )
}
