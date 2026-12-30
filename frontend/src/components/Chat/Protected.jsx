import Dialog from '../ui/Dialog.jsx'

const LINES = [
  'No other account can open your chats or memory. Each guest gets a new, separate account.',
  'A guest account and everything in it is deleted after about 2 hours without a message.',
  'A guest can spend $1 a day. At the limit, new answers are refused.',
  'After 10 wrong passwords, that visitor waits up to 15 minutes to try that account again.',
  'Your question, and the parts of your chat, memory and files it needs, go to the AI model’s host to be answered.',
]

export default function Protected({ onClose }) {
  return (
    <Dialog title="How this chat is protected" onClose={onClose}>
      <div className="pb">{LINES.map(l => <p key={l}>{l}</p>)}</div>
    </Dialog>
  )
}
