import { DollarSign, Clock, Cpu } from 'lucide-react'
import Spinner from '@/components/ui/Spinner'

interface Props {
  cost: number | null
  time: string | null
  gpuHours: number | null
  loading: boolean
}

export default function CostPreview({ cost, time, gpuHours, loading }: Props) {
  if (loading) {
    return (
      <div className="flex items-center gap-3 p-4 bg-white/[0.03] rounded-xl">
        <Spinner size="sm" />
        <span className="text-sm text-gray-500">Estimating cost...</span>
      </div>
    )
  }

  if (cost === null) return null

  return (
    <div className="grid grid-cols-3 gap-3">
      <div className="flex items-center gap-3 p-4 bg-brand-500/10 rounded-xl">
        <DollarSign className="w-5 h-5 text-brand-500" />
        <div>
          <p className="text-lg font-semibold text-brand-700">${cost.toFixed(2)}</p>
          <p className="text-xs text-brand-500">Estimated cost</p>
        </div>
      </div>
      <div className="flex items-center gap-3 p-4 bg-white/[0.03] rounded-xl">
        <Clock className="w-5 h-5 text-gray-400" />
        <div>
          <p className="text-lg font-semibold text-white">{time ?? '—'}</p>
          <p className="text-xs text-gray-500">Est. duration</p>
        </div>
      </div>
      <div className="flex items-center gap-3 p-4 bg-white/[0.03] rounded-xl">
        <Cpu className="w-5 h-5 text-gray-400" />
        <div>
          <p className="text-lg font-semibold text-white">{gpuHours?.toFixed(1) ?? '—'}</p>
          <p className="text-xs text-gray-500">GPU hours</p>
        </div>
      </div>
    </div>
  )
}
