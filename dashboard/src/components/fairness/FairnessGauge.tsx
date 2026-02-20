import { CheckCircle, XCircle } from 'lucide-react'

interface FairnessGaugeProps {
  label: string
  value: number
  pass: boolean
  /** Threshold to determine pass/fail coloring. Default: value itself is 0-1 */
  min?: number
  max?: number
}

export default function FairnessGauge({
  label,
  value,
  pass,
  min = 0,
  max = 1,
}: FairnessGaugeProps) {
  // SVG semicircle gauge
  const size = 120
  const strokeWidth = 10
  const radius = (size - strokeWidth) / 2
  const circumference = Math.PI * radius // semicircle

  const normalized = Math.max(0, Math.min(1, (value - min) / (max - min)))
  const offset = circumference - normalized * circumference

  const color = pass ? '#10b981' : '#ef4444'
  const bgColor = pass ? '#d1fae5' : '#fecaca'

  return (
    <div className="flex flex-col items-center">
      <div className="relative" style={{ width: size, height: size / 2 + 16 }}>
        <svg width={size} height={size / 2 + 8} viewBox={`0 0 ${size} ${size / 2 + 8}`}>
          {/* Background arc */}
          <path
            d={`M ${strokeWidth / 2} ${size / 2} A ${radius} ${radius} 0 0 1 ${size - strokeWidth / 2} ${size / 2}`}
            fill="none"
            stroke="#f3f4f6"
            strokeWidth={strokeWidth}
            strokeLinecap="round"
          />
          {/* Value arc */}
          <path
            d={`M ${strokeWidth / 2} ${size / 2} A ${radius} ${radius} 0 0 1 ${size - strokeWidth / 2} ${size / 2}`}
            fill="none"
            stroke={color}
            strokeWidth={strokeWidth}
            strokeLinecap="round"
            strokeDasharray={circumference}
            strokeDashoffset={offset}
            className="transition-all duration-700 ease-out"
          />
        </svg>
        {/* Value text */}
        <div className="absolute inset-x-0 bottom-0 flex flex-col items-center">
          <span className="text-lg font-bold text-gray-900">{value.toFixed(2)}</span>
        </div>
      </div>

      {/* Pass/Fail badge */}
      <div
        className={`mt-2 inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-bold ${
          pass ? 'bg-emerald-100 text-emerald-700' : 'bg-red-100 text-red-700'
        }`}
      >
        {pass ? <CheckCircle className="w-3.5 h-3.5" /> : <XCircle className="w-3.5 h-3.5" />}
        {pass ? 'PASS' : 'FAIL'}
      </div>

      {/* Label */}
      <p className="mt-1.5 text-xs text-gray-500 text-center">{label}</p>
    </div>
  )
}
