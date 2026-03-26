import { motion } from 'framer-motion'

interface DriftGaugeProps {
  score: number
  threshold: number
  label?: string
}

export default function DriftGauge({ score, threshold, label }: DriftGaugeProps) {
  const max = Math.max(threshold * 1.5, score * 1.2, 0.2)
  const pct = Math.min((score / max) * 100, 100)
  const thresholdPct = Math.min((threshold / max) * 100, 100)

  // Zones: green < 60% of threshold, amber 60-80%, red > 80%
  const ratio = threshold > 0 ? score / threshold : 0
  const barColor =
    ratio < 0.6 ? 'bg-emerald-500' : ratio < 0.8 ? 'bg-amber-500' : 'bg-red-500'

  return (
    <div className="space-y-1.5">
      {label && (
        <div className="flex items-center justify-between">
          <span className="text-xs font-medium text-gray-600">{label}</span>
          <span className="text-xs font-mono text-gray-500">
            {score.toFixed(3)} / {threshold}
          </span>
        </div>
      )}
      <div className="relative h-3 bg-white/[0.06] rounded-full overflow-hidden">
        {/* Fill */}
        <motion.div
          initial={{ width: 0 }}
          animate={{ width: `${pct}%` }}
          transition={{ duration: 0.6, ease: 'easeOut' }}
          className={`absolute inset-y-0 left-0 rounded-full ${barColor}`}
        />
        {/* Threshold marker */}
        <div
          className="absolute top-0 bottom-0 w-0.5 bg-gray-800/40"
          style={{ left: `${thresholdPct}%` }}
        />
      </div>
    </div>
  )
}
