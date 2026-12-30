import { useState } from 'react'

export default function useDialogs({ settings, files, setSideOpen }) {
  const [memTab, setMemTab] = useState(null)
  const [graphOpen, setGraphOpen] = useState(false)
  const [settingsTab, setSettingsTab] = useState('account')

  return {
    memTab, setMemTab, graphOpen, setGraphOpen, settingsTab, setSettingsTab,
    openMemory(tab) { setSideOpen(false); setMemTab(tab) },
    openFiles() { setSideOpen(false); files.setFilesOpen(true) },
    openSettings(tab) { setSideOpen(false); setSettingsTab(tab); settings.setSettingsOpen(true) },
  }
}
