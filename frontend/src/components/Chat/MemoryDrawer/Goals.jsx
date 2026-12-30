import { usePanelProps } from '../PanelPropsContext.js'

const FILTERS = [['all', 'All'], ['active', 'Active'], ['paused', 'Paused'], ['completed', 'Completed']]

export default function Goals() {
  const p = usePanelProps()
  const g = p.goals
  const chatId = p.conv.activeConvId

  return (
    <>
      <p><button type="button" className="line" onClick={g.openCreate}>New goal</button></p>
      {g.formOpen && (
        <form className="card" onSubmit={e => { e.preventDefault(); g.saveGoal() }}>
          <label className="f"><span>Title</span><input type="text" autoFocus value={g.formTitle} onChange={e => g.setFormTitle(e.target.value)} /></label>
          <label className="f"><span>Description (optional)</span><textarea rows={2} value={g.formDesc} onChange={e => g.setFormDesc(e.target.value)} /></label>
          <label className="f"><span>Status</span>
            <select value={g.formStatus} onChange={e => g.setFormStatus(e.target.value)}>
              {FILTERS.slice(1).map(([v, t]) => <option key={v} value={v}>{t}</option>)}
            </select>
          </label>
          <div className="row">
            <button type="submit" className="btn" disabled={g.formSaving || !g.formTitle.trim()}>{g.editTarget ? 'Save goal' : 'Create goal'}</button>
            <button type="button" className="text" onClick={() => g.setFormOpen(false)}>Cancel</button>
          </div>
        </form>
      )}
      <div className="seg" role="group" aria-label="Filter goals">
        {FILTERS.map(([v, t]) => <button key={v} type="button" className="text" aria-pressed={g.statusFilter === v} onClick={() => g.changeFilter(v)}>{t}</button>)}
      </div>
      {g.goalsNote && <p className="sm" role="status">{g.goalsNote.text}</p>}
      {g.goalsLoading && g.goals.length === 0 && <p className="sm">Loading…</p>}
      {!g.goalsLoading && g.goals.length === 0 && <p className="sm">No goals here yet.</p>}
      {g.goals.map(goal => {
        const linked = goal.linked_conversation_ids || []
        const here = chatId && linked.includes(chatId)
        return (
          <div key={goal.id} className="fact">
            <p>{goal.title}</p>
            <div className="sm wrap">
              {goal.description && `${goal.description} · `}{goal.status}
              {linked.length > 0 && ` · linked to ${linked.length} chat${linked.length > 1 ? 's' : ''}`}
            </div>
            <div className="row">
              {goal.status !== 'completed' && <button type="button" className="text" onClick={() => g.toggleStatus(goal)}>{goal.status === 'active' ? 'Pause' : 'Resume'}</button>}
              {chatId && goal.status === 'active' && <button type="button" className="text" disabled={here} onClick={() => g.linkConversation(goal.id, chatId)}>{here ? 'Linked to this chat' : 'Link to this chat'}</button>}
              <button type="button" className="text" onClick={() => g.openEdit(goal)}>Edit</button>
              <button type="button" className="text" onClick={() => g.deleteGoal(goal.id)}>Delete</button>
            </div>
          </div>
        )
      })}
    </>
  )
}
