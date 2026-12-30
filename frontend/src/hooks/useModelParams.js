import { useState } from 'react'

export default function useModelParams() {
  const [selectedModel, setSelectedModel] = useState('auto')
  // The model for a chat that has no first message yet. An open chat keeps its own (locked_model).
  const [nextChatModel, setNextChatModel] = useState('')
  const [compareMode, setCompareMode] = useState(false)
  // null = default (the 3 role models); otherwise an admin/user-picked list of up to 4 model ids.
  const [compareModels, setCompareModels] = useState(null)
  const [paramsOpen, setParamsOpen] = useState(false)
  const [tempEnabled, setTempEnabled] = useState(false)
  const [temperature, setTemperature] = useState(0.7)
  const [tokensEnabled, setTokensEnabled] = useState(false)
  const [maxTokens, setMaxTokens] = useState(1024)
  const [topPEnabled, setTopPEnabled] = useState(false)
  const [topP, setTopP] = useState(0.9)

  return {
    selectedModel, setSelectedModel,
    nextChatModel, setNextChatModel,
    compareMode, setCompareMode,
    compareModels, setCompareModels,
    paramsOpen, setParamsOpen,
    tempEnabled, setTempEnabled,
    temperature, setTemperature,
    tokensEnabled, setTokensEnabled,
    maxTokens, setMaxTokens,
    topPEnabled, setTopPEnabled,
    topP, setTopP,
  }
}
