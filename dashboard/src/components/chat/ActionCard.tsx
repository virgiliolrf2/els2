import {
  Play,
  DollarSign,
  Rocket,
  ArrowRight,
  FileDown,
  Check,
  X,
  Loader2,
  XCircle,
  Trash2,
  Download,
  Upload,
  Split,
  RefreshCw,
  GitCompare,
  Bell,
  BellOff,
  FlaskConical,
  Workflow,
  PlayCircle,
  Shield,
  Search,
} from 'lucide-react'
import type { ChatAction, ActionType } from '@/store/chat'

const ACTION_STYLES: Record<ActionType, { color: string; icon: typeof Play }> = {
  create_job: { color: 'emerald', icon: Play },
  estimate_cost: { color: 'blue', icon: DollarSign },
  cancel_job: { color: 'red', icon: XCircle },
  delete_job: { color: 'red', icon: Trash2 },
  import_hf_dataset: { color: 'purple', icon: Download },
  import_url_dataset: { color: 'purple', icon: Upload },
  split_dataset: { color: 'indigo', icon: Split },
  convert_dataset: { color: 'indigo', icon: RefreshCw },
  delete_dataset: { color: 'red', icon: Trash2 },
  filter_dataset: { color: 'teal', icon: FileDown },
  register_model: { color: 'cyan', icon: Rocket },
  promote_model: { color: 'violet', icon: ArrowRight },
  deploy_model: { color: 'cyan', icon: Rocket },
  compare_models: { color: 'blue', icon: GitCompare },
  create_monitor: { color: 'orange', icon: Bell },
  acknowledge_alert: { color: 'orange', icon: BellOff },
  create_experiment: { color: 'violet', icon: FlaskConical },
  create_pipeline: { color: 'indigo', icon: Workflow },
  run_pipeline: { color: 'emerald', icon: PlayCircle },
  search_hf_datasets: { color: 'purple', icon: Search },
  navigate: { color: 'gray', icon: ArrowRight },
  set_spending_limit: { color: 'amber', icon: Shield },
}

const COLOR_MAP: Record<string, { border: string; bg: string; icon: string; btn: string }> = {
  emerald: {
    border: 'border-emerald-200 dark:border-emerald-700',
    bg: 'bg-emerald-50 dark:bg-emerald-900/30',
    icon: 'text-emerald-600 dark:text-emerald-400',
    btn: 'bg-emerald-600 hover:bg-emerald-700 text-white',
  },
  blue: {
    border: 'border-blue-200 dark:border-blue-700',
    bg: 'bg-blue-50 dark:bg-blue-900/30',
    icon: 'text-blue-600 dark:text-blue-400',
    btn: 'bg-blue-600 hover:bg-blue-700 text-white',
  },
  cyan: {
    border: 'border-cyan-200 dark:border-cyan-700',
    bg: 'bg-cyan-50 dark:bg-cyan-900/30',
    icon: 'text-cyan-600 dark:text-cyan-400',
    btn: 'bg-cyan-600 hover:bg-cyan-700 text-white',
  },
  gray: {
    border: 'border-gray-200 dark:border-gray-600',
    bg: 'bg-gray-50 dark:bg-gray-800/50',
    icon: 'text-gray-600 dark:text-gray-400',
    btn: 'bg-gray-600 hover:bg-gray-700 text-white',
  },
  amber: {
    border: 'border-amber-200 dark:border-amber-700',
    bg: 'bg-amber-50 dark:bg-amber-900/30',
    icon: 'text-amber-600 dark:text-amber-400',
    btn: 'bg-amber-600 hover:bg-amber-700 text-white',
  },
  red: {
    border: 'border-red-200 dark:border-red-700',
    bg: 'bg-red-50 dark:bg-red-900/30',
    icon: 'text-red-600 dark:text-red-400',
    btn: 'bg-red-600 hover:bg-red-700 text-white',
  },
  purple: {
    border: 'border-purple-200 dark:border-purple-700',
    bg: 'bg-purple-50 dark:bg-purple-900/30',
    icon: 'text-purple-600 dark:text-purple-400',
    btn: 'bg-purple-600 hover:bg-purple-700 text-white',
  },
  indigo: {
    border: 'border-indigo-200 dark:border-indigo-700',
    bg: 'bg-indigo-50 dark:bg-indigo-900/30',
    icon: 'text-indigo-600 dark:text-indigo-400',
    btn: 'bg-indigo-600 hover:bg-indigo-700 text-white',
  },
  teal: {
    border: 'border-teal-200 dark:border-teal-700',
    bg: 'bg-teal-50 dark:bg-teal-900/30',
    icon: 'text-teal-600 dark:text-teal-400',
    btn: 'bg-teal-600 hover:bg-teal-700 text-white',
  },
  violet: {
    border: 'border-violet-200 dark:border-violet-700',
    bg: 'bg-violet-50 dark:bg-violet-900/30',
    icon: 'text-violet-600 dark:text-violet-400',
    btn: 'bg-violet-600 hover:bg-violet-700 text-white',
  },
  orange: {
    border: 'border-orange-200 dark:border-orange-700',
    bg: 'bg-orange-50 dark:bg-orange-900/30',
    icon: 'text-orange-600 dark:text-orange-400',
    btn: 'bg-orange-600 hover:bg-orange-700 text-white',
  },
}

function formatParams(params: Record<string, unknown>): string[] {
  const lines: string[] = []
  for (const [key, val] of Object.entries(params)) {
    if (val === undefined || val === null) continue
    const label = key.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase())
    lines.push(`${label}: ${String(val)}`)
  }
  return lines.slice(0, 8) // max 8 params shown
}

interface Props {
  action: ChatAction
  onConfirm?: (id: string) => void
  onReject?: (id: string) => void
}

export default function ActionCard({ action, onConfirm, onReject }: Props) {
  const style = ACTION_STYLES[action.type] || ACTION_STYLES.navigate
  const colors = COLOR_MAP[style.color] || COLOR_MAP.gray
  const Icon = style.icon
  const params = formatParams(action.params)

  return (
    <div className={`rounded-xl border ${colors.border} ${colors.bg} p-3`}>
      {/* Header */}
      <div className="flex items-center gap-2 mb-1.5">
        <Icon className={`w-4 h-4 ${colors.icon}`} />
        <span className="text-sm font-semibold text-gray-900 dark:text-gray-100">
          {action.label}
        </span>
      </div>

      {/* Description */}
      <p className="text-xs text-gray-600 dark:text-gray-300 mb-2">
        {action.description}
      </p>

      {/* Params */}
      {params.length > 0 && (
        <div className="text-xs text-gray-500 dark:text-gray-400 space-y-0.5 mb-2.5 font-mono bg-white/60 dark:bg-black/20 rounded-lg px-2 py-1.5">
          {params.map((p) => (
            <div key={p}>{p}</div>
          ))}
        </div>
      )}

      {/* Action buttons / status */}
      {action.status === 'pending' && (
        <div className="flex gap-2">
          <button
            onClick={() => onConfirm?.(action.id)}
            className={`flex-1 py-1.5 px-3 rounded-lg text-xs font-medium transition-colors ${colors.btn}`}
          >
            Confirm
          </button>
          <button
            onClick={() => onReject?.(action.id)}
            className="flex-1 py-1.5 px-3 rounded-lg text-xs font-medium text-gray-600 dark:text-gray-300 hover:bg-gray-200 dark:hover:bg-gray-600 transition-colors"
          >
            Reject
          </button>
        </div>
      )}

      {action.status === 'executing' && (
        <div className="flex items-center gap-2 text-xs text-gray-500 dark:text-gray-400">
          <Loader2 className="w-3.5 h-3.5 animate-spin" />
          Executing...
        </div>
      )}

      {action.status === 'done' && (
        <div className="flex items-center gap-2 text-xs text-emerald-600 dark:text-emerald-400">
          <Check className="w-3.5 h-3.5" />
          Completed
        </div>
      )}

      {action.status === 'declined' && (
        <div className="flex items-center gap-2 text-xs text-gray-400 dark:text-gray-500">
          <X className="w-3.5 h-3.5" />
          Declined
        </div>
      )}

      {action.status === 'failed' && (
        <div className="flex items-center gap-2 text-xs text-red-500 dark:text-red-400">
          <X className="w-3.5 h-3.5" />
          Failed
        </div>
      )}
    </div>
  )
}
