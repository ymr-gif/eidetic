export default function ParamSlider({ label, enabled, onToggle, value, onChange, min, max, step, fmt }) {
  return (
    <div style={{ padding: '4px 10px' }}>
      <label className="row">
        <input type="checkbox" checked={enabled} onChange={e => onToggle(e.target.checked)} />
        <span className="grow">{label}</span>
        <span className="sm">{enabled ? (fmt ? fmt(value) : value) : 'default'}</span>
      </label>
      <input type="range" aria-label={label} min={min} max={max} step={step} value={value} disabled={!enabled}
        onChange={e => onChange(parseFloat(e.target.value))} />
    </div>
  )
}
