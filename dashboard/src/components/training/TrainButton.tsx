import { useState } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import { Rocket, Check, Loader2 } from 'lucide-react'

type State = 'idle' | 'loading' | 'success'

interface Props {
  disabled: boolean
  onClick: () => Promise<void>
}

export default function TrainButton({ disabled, onClick }: Props) {
  const [state, setState] = useState<State>('idle')

  const handleClick = async () => {
    if (state !== 'idle' || disabled) return
    setState('loading')
    try {
      await onClick()
      setState('success')
      setTimeout(() => setState('idle'), 2000)
    } catch {
      setState('idle')
    }
  }

  return (
    <motion.button
      whileHover={!disabled && state === 'idle' ? { scale: 1.02 } : undefined}
      whileTap={!disabled && state === 'idle' ? { scale: 0.98 } : undefined}
      onClick={handleClick}
      disabled={disabled || state !== 'idle'}
      className={`
        w-full py-4 px-8 rounded-2xl text-lg font-display font-semibold transition-all duration-300
        flex items-center justify-center gap-3
        focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 focus-visible:ring-brand-500
        ${state === 'success'
          ? 'bg-brand-gradient text-white shadow-brand-lg'
          : state === 'loading'
          ? 'bg-brand-gradient text-white cursor-wait opacity-80'
          : disabled
          ? 'bg-gray-200 text-gray-400 cursor-not-allowed'
          : 'bg-brand-gradient text-white hover:brightness-110 shadow-brand-lg hover:shadow-brand-lg'
        }
      `}
    >
      <AnimatePresence mode="wait">
        {state === 'loading' ? (
          <motion.div key="loading" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
            <Loader2 className="w-6 h-6 animate-spin" />
          </motion.div>
        ) : state === 'success' ? (
          <motion.div
            key="success"
            initial={{ opacity: 0, scale: 0.5 }}
            animate={{ opacity: 1, scale: 1 }}
            exit={{ opacity: 0 }}
            className="flex items-center gap-2"
          >
            <Check className="w-6 h-6" />
            <span>Training Started!</span>
          </motion.div>
        ) : (
          <motion.div
            key="idle"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            className="flex items-center gap-2"
          >
            <Rocket className="w-6 h-6" />
            <span>Start Training</span>
          </motion.div>
        )}
      </AnimatePresence>
    </motion.button>
  )
}
