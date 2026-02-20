import { motion } from 'framer-motion'

interface ToggleProps {
  enabled: boolean
  onChange: (enabled: boolean) => void
  label?: string
}

export default function Toggle({ enabled, onChange, label }: ToggleProps) {
  return (
    <div
      className="flex items-center gap-3 cursor-pointer"
      onClick={() => onChange(!enabled)}
    >
      <button
        type="button"
        role="switch"
        aria-checked={enabled}
        className={`
          relative inline-flex h-6 w-11 items-center rounded-full transition-colors duration-200
          ${enabled ? 'bg-brand-500' : 'bg-gray-200'}
        `}
      >
        <motion.span
          animate={{ x: enabled ? 24 : 4 }}
          transition={{ type: 'spring', stiffness: 500, damping: 30 }}
          className="absolute h-4 w-4 rounded-full bg-white shadow-sm"
        />
      </button>
      {label && <span className="text-sm text-gray-700 select-none">{label}</span>}
    </div>
  )
}
