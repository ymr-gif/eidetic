import { useState, useCallback, useEffect, useRef } from 'react'
import { errorText } from '../lib/api.js'

// Two /api on purpose: the backend mounts this router under /api and the proxy strips one.
const URL_TRANSCRIBE = '/api/api/transcribe'

export default function useVoice(token, onTranscription, onError) {
  const [recording, setRecording] = useState(false)
  const [transcribing, setTranscribing] = useState(false)
  const [voiceAvailable, setVoiceAvailable] = useState(null)

  const recorderRef = useRef(null)
  const chunksRef = useRef([])
  const streamRef = useRef(null)

  const authHeaders = { 'Authorization': `Bearer ${token}` }

  useEffect(() => {
    // an empty recording is refused with 503 when voice is off and 400 when it is on
    const probe = new FormData()
    probe.append('file', new Blob([], { type: 'audio/webm' }), 'probe.webm')
    fetch(URL_TRANSCRIBE, { method: 'POST', headers: authHeaders, body: probe })
      .then(r => setVoiceAvailable(r.ok || r.status === 400))
      .catch(() => setVoiceAvailable(false))
  }, [])

  const startRecording = useCallback(async () => {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      streamRef.current = stream
      chunksRef.current = []

      const rec = new MediaRecorder(stream, { mimeType: 'audio/webm' })
      recorderRef.current = rec

      rec.ondataavailable = (e) => {
        if (e.data.size > 0) chunksRef.current.push(e.data)
      }

      rec.onstop = async () => {
        setRecording(false)
        setTranscribing(true)

        const blob = new Blob(chunksRef.current, { type: 'audio/webm' })
        const fd = new FormData()
        fd.append('file', blob, 'recording.webm')

        try {
          const r = await fetch(URL_TRANSCRIBE, {
            method: 'POST', headers: authHeaders, body: fd,
          })
          if (r.ok) {
            const data = await r.json()
            if (data.text) onTranscription(data.text)
          } else {
            if (r.status === 503) setVoiceAvailable(false)
            onError?.(errorText(r.status, await r.json().catch(() => null)))
          }
        } catch { onError?.('Could not reach the server') } finally {
          setTranscribing(false)
        }
      }

      rec.start()
      setRecording(true)
    } catch { onError?.('The microphone is not available') }
  }, [token])

  const stopRecording = useCallback(() => {
    if (recorderRef.current && recorderRef.current.state === 'recording') {
      recorderRef.current.stop()
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach(t => t.stop())
      streamRef.current = null
    }
  }, [])

  useEffect(() => {
    return () => {
      if (recorderRef.current && recorderRef.current.state === 'recording') {
        recorderRef.current.stop()
      }
      if (streamRef.current) {
        streamRef.current.getTracks().forEach(t => t.stop())
      }
    }
  }, [])

  return { recording, transcribing, voiceAvailable, startRecording, stopRecording }
}
