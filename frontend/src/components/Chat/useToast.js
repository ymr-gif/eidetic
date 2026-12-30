import { useRef, useState } from 'react'

export default function useToast() {
  const [toast, setToast] = useState(null)
  const timer = useRef(null)
  function showToast(msg) {
    clearTimeout(timer.current)
    setToast(msg)
    timer.current = setTimeout(() => setToast(null), 5000)
  }
  return [toast, showToast]
}
