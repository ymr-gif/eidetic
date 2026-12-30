import { useState, useEffect } from 'react'

// An <img> cannot send the login token, so fetch the picture with it and show the result.
export default function AuthImage({ token, src, alt, style }) {
  const [url, setUrl] = useState('')

  useEffect(() => {
    let gone = false, objectUrl = ''
    setUrl('')
    fetch(src, { headers: { 'Authorization': `Bearer ${token}` } })
      .then(r => r.ok ? r.blob() : null)
      .then(b => {
        if (!b || gone) return
        objectUrl = URL.createObjectURL(b)
        setUrl(objectUrl)
      })
      .catch(() => {})
    return () => { gone = true; if (objectUrl) URL.revokeObjectURL(objectUrl) }
  }, [token, src])

  return url ? <img src={url} alt={alt} style={style} /> : null
}
