import { motion } from 'framer-motion'

interface GlowEffectProps {
  variant?: 'brand' | 'cyan' | 'mixed'
  intensity?: 'low' | 'medium' | 'high'
  animate?: boolean
  className?: string
}

const opacityMap = { low: 0.04, medium: 0.07, high: 0.12 }

const blobColors = {
  brand: ['rgba(16,185,129,VAR)', 'rgba(16,185,129,VAR)'],
  cyan: ['rgba(6,182,212,VAR)', 'rgba(6,182,212,VAR)'],
  mixed: ['rgba(16,185,129,VAR)', 'rgba(6,182,212,VAR)'],
}

export default function GlowEffect({
  variant = 'mixed',
  intensity = 'low',
  animate = true,
  className = '',
}: GlowEffectProps) {
  const opacity = opacityMap[intensity]
  const [c1, c2] = blobColors[variant].map((c) =>
    c.replace('VAR', String(opacity)),
  )

  const drift = animate
    ? {
        x: [0, 20, -10, 0],
        y: [0, -15, 10, 0],
        transition: { duration: 18, repeat: Infinity, repeatType: 'mirror' as const, ease: 'easeInOut' },
      }
    : undefined

  return (
    <div
      className={`absolute inset-0 pointer-events-none overflow-hidden ${className}`}
      aria-hidden="true"
    >
      <motion.div
        className="absolute w-[400px] h-[400px] rounded-full blur-[120px]"
        style={{ background: c1, top: '20%', left: '10%' }}
        animate={drift}
      />
      <motion.div
        className="absolute w-[300px] h-[300px] rounded-full blur-[120px]"
        style={{ background: c2, bottom: '10%', right: '15%' }}
        animate={
          animate
            ? {
                x: [0, -15, 12, 0],
                y: [0, 10, -20, 0],
                transition: { duration: 22, repeat: Infinity, repeatType: 'mirror' as const, ease: 'easeInOut' },
              }
            : undefined
        }
      />
    </div>
  )
}
