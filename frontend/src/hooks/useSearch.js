import { useState, useCallback, useEffect } from 'react'
import { apiCall } from '../lib/api.js'

export default function useSearch(token) {
  const [searchOpen, setSearchOpen]     = useState(false)
  const [searchQuery, setSearchQuery]   = useState('')
  const [searchScope, setSearchScope]   = useState('all')
  const [searchResults, setSearchResults] = useState(null)
  const [searchLoading, setSearchLoading] = useState(false)

  const [searchError, setSearchError] = useState('')

  const runSearch = useCallback(async (q, scope) => {
    if (!q.trim()) { setSearchResults(null); return }
    setSearchLoading(true)
    const qs = new URLSearchParams({ q: q.trim(), scope })
    const res = await apiCall(token, 'GET', `/api/search?${qs}`)
    setSearchResults(res.ok ? res.data : null)
    setSearchError(res.ok ? '' : res.error)
    setSearchLoading(false)
  }, [token])

  useEffect(() => {
    if (!searchQuery.trim()) { setSearchResults(null); return }
    const tid = setTimeout(() => runSearch(searchQuery, searchScope), 300)
    return () => clearTimeout(tid)
  }, [searchQuery, searchScope])

  function clearSearch() { setSearchError(''); setSearchQuery(''); setSearchResults(null) }

  return {
    searchOpen, setSearchOpen,
    searchQuery, setSearchQuery,
    searchScope, setSearchScope,
    searchResults,
    searchLoading,
    searchError,
    clearSearch,
  }
}
