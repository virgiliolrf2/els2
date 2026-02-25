import { motion } from 'framer-motion'
import type { ChatMessage as ChatMessageType } from '@/store/chat'
import ActionCard from './ActionCard'

function formatInlineMarkdown(text: string) {
  // Bold: **text**
  const parts = text.split(/(\*\*.*?\*\*|`[^`]+`)/g)
  return parts.map((part, i) => {
    if (part.startsWith('**') && part.endsWith('**')) {
      return <strong key={i}>{part.slice(2, -2)}</strong>
    }
    if (part.startsWith('`') && part.endsWith('`')) {
      return (
        <code key={i} className="px-1 py-0.5 bg-black/10 dark:bg-white/10 rounded text-[0.85em] font-mono">
          {part.slice(1, -1)}
        </code>
      )
    }
    // Newlines
    return part.split('\n').map((line, j, arr) => (
      <span key={`${i}-${j}`}>
        {line}
        {j < arr.length - 1 && <br />}
      </span>
    ))
  })
}

interface Props {
  message: ChatMessageType
  onConfirm?: (id: string) => void
  onReject?: (id: string) => void
}

export default function ChatMessage({ message, onConfirm, onReject }: Props) {
  const isUser = message.role === 'user'

  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.2 }}
      className={`flex ${isUser ? 'justify-end' : 'justify-start'}`}
    >
      <div className="max-w-[85%] flex flex-col gap-2">
        <div
          className={`px-3.5 py-2.5 text-sm leading-relaxed ${
            isUser
              ? 'bg-gradient-to-br from-brand-500 to-brand-600 text-white rounded-2xl rounded-br-sm'
              : 'bg-gray-100 dark:bg-gray-700 text-gray-800 dark:text-gray-100 rounded-2xl rounded-bl-sm'
          }`}
        >
          {formatInlineMarkdown(message.content)}
        </div>
        {message.actions && message.actions.length > 0
          ? message.actions.map((act) => (
              <ActionCard
                key={act.id}
                action={act}
                onConfirm={onConfirm}
                onReject={onReject}
              />
            ))
          : message.action && (
              <ActionCard
                action={message.action}
                onConfirm={onConfirm}
                onReject={onReject}
              />
            )}
      </div>
    </motion.div>
  )
}
