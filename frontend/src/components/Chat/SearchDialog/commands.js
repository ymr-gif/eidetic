export default function commands(p, q, go) {
  const { conv, modelParams, settings, catalog } = p
  const chat = conv.conversations.find(c => c.id === conv.activeConvId)
  const list = [
    ['New chat', go.newChat],
    ['Open Memory', () => go.memory('facts')],
    ['Open Goals', () => go.memory('goals')],
    ['Open Insights', () => go.memory('insights')],
    ['How your memory connects', go.graph],
    ['Open Files', go.files],
    ['Settings', () => go.settings('account')],
    ['Look: light or dark', () => go.settings('look')],
    ['Notifications', () => go.settings('notif')],
    ['Usage', () => go.settings('usage')],
    ['Automations', () => go.settings('auto')],
    ['Connected apps', () => go.settings('apps')],
    ['Instructions for this chat', () => go.settings('chat')],
    ['API key, email and webhook', () => go.settings('account')],
    ['Choose a model', p.openModels],
    [modelParams.compareMode ? 'Stop comparing' : 'Compare two models', () => modelParams.setCompareMode(!modelParams.compareMode)],
    ['Use Auto', () => p.pickModel('auto')],
    ...['llama', 'coder', 'reasoning'].filter(k => catalog.roleModels?.[k]).map(k => [`Use ${catalog.roleModels[k].label}`, () => modelParams.setSelectedModel(k)]),
    ...(chat ? [
      ['Export this chat as text', () => conv.exportConv(chat.id, chat.title || 'conversation')],
      ['Export this chat as data', () => conv.exportConv(chat.id, chat.title || 'conversation', 'json')],
    ] : []),
    ['Sign out', go.signOut],
  ]
  const needle = q.trim().toLowerCase()
  if (!needle) return list
  const found = list.filter(([label]) => label.toLowerCase().includes(needle))
  if (needle.length < 2) return found
  const models = (catalog.models || [])
    .filter(m => m.id.toLowerCase().includes(needle) || (m.label || '').toLowerCase().includes(needle))
    .slice(0, 6)
  for (const m of models) {
    const label = m.label || m.id
    // a role model's id is picked by its role, so the message box shows one entry for it
    found.push([`Model: ${label}`, () => modelParams.setSelectedModel(catalog.roleKeyForId(m.id) || m.id)])
    if (chat) found.push([`Fix ${label} for this chat`, async () => {
      const res = await settings.lockModel(m.id)
      if (!res.ok) p.showToast(res.error || 'Could not fix the model')
    }])
  }
  return found
}
