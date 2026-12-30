import s, { ALERT } from '../../../lib/chatStyles.js'
import { usePanelProps } from '../PanelPropsContext.js'
import CatalogRow from './CatalogRow.jsx'
import RolesStrip from './RolesStrip.jsx'
import { sortCatalogRows, describeScan, describeNext } from './catalogSort.js'

const STATUS_OPTIONS = ['', 'live', 'timeout', 'error', 'not_found', 'gone', 'delisted']

export default function ModelCatalogPanel() {
  const p = usePanelProps()
  const { rows, scanMeta, nextCheckAt, smallCheck, loading, error, query, setQuery, statusFilter, setStatusFilter, rescanning, rescanMsg, rescan, patchModel, verifyModel, savingId, reload } = p.adminModels

  const sortedRows = sortCatalogRows(rows)
  const scan = describeScan(scanMeta)
  const next = describeNext(nextCheckAt, smallCheck)

  return (
    <div style={s.dockPane}>
      <div style={s.modelsHdr}>
        <div style={s.modelsTitleRow}>
          <span style={s.modelsTitle}>◇ Model Catalog</span>
          <button onClick={reload} style={s.refreshBtn} disabled={loading}>{loading ? '…' : '↻'}</button>
        </div>
        <div style={s.modelsFilterRow}>
          <input value={query} onChange={e => setQuery(e.target.value)} placeholder="Search id or label…"
            style={{ ...s.sideSearchInput, flex:1 }} />
          <select value={statusFilter} onChange={e => setStatusFilter(e.target.value)} style={s.modelsSelect}>
            {STATUS_OPTIONS.map(opt => <option key={opt} value={opt}>{opt || 'all status'}</option>)}
          </select>
        </div>
        <div style={s.modelsScanRow}>
          <button onClick={rescan} disabled={rescanning} style={s.actionBtn}>
            {rescanning ? 'Queuing…' : '↺ Rescan'}
          </button>
          <span style={s.modelsScanMeta} title={scan.title}>{rescanMsg || scan.text}</span>
        </div>
        {next && <div style={{ ...s.modelsScanMeta, flex:'none', whiteSpace:'normal' }}>{next}</div>}
      </div>
      <div style={s.modelsBody}>
        <RolesStrip token={p.token} enabledKey={rows.filter(r => r.enabled).map(r => r.id).join()} />
        {error && <div style={{ fontSize:'13px', color:ALERT, marginBottom:'0.5rem' }}>{error}</div>}
        {loading && rows.length === 0 && <p style={s.emptyMem}>Loading…</p>}
        {!loading && rows.length === 0 && <p style={s.emptyMem}>No models match.</p>}
        {sortedRows.map(row => (
          <CatalogRow key={row.id} row={row} onSave={patchModel} onVerify={verifyModel} saving={savingId === row.id} />
        ))}
      </div>
    </div>
  )
}
