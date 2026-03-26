import { ArrowRight, Eye, Archive, Trash2, TrendingDown, Layers, Clock } from 'lucide-react'
import { motion } from 'framer-motion'
import Button from '@/components/ui/Button'

interface KanbanModelCardProps {
  name: string
  version?: number
  loss?: number | null
  method?: string | null
  timeAgo: string
  stage: 'draft' | 'staging' | 'production'
  onPromote?: () => void
  onDetails: () => void
  onArchive?: () => void
  onDelete?: () => void
}

export default function KanbanModelCard({
  name,
  version,
  loss,
  method,
  timeAgo,
  stage,
  onPromote,
  onDetails,
  onArchive,
  onDelete,
}: KanbanModelCardProps) {
  return (
    <motion.div
      layout
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      className="bg-white/5 rounded-xl border border-white/10 p-4 shadow-sm hover:shadow-card transition-shadow"
    >
      <div className="flex items-start justify-between mb-3">
        <div className="min-w-0 flex-1">
          <p className="text-sm font-semibold text-white truncate">{name}</p>
          {version != null && (
            <span className="text-[11px] font-mono text-gray-400">v{version}</span>
          )}
        </div>
      </div>

      {/* Metrics */}
      <div className="flex items-center gap-3 text-xs text-gray-500 mb-3">
        {loss != null && (
          <span className="flex items-center gap-1">
            <TrendingDown className="w-3 h-3" />
            {loss.toFixed(4)}
          </span>
        )}
        {method && (
          <span className="flex items-center gap-1">
            <Layers className="w-3 h-3" />
            {method}
          </span>
        )}
        <span className="flex items-center gap-1">
          <Clock className="w-3 h-3" />
          {timeAgo}
        </span>
      </div>

      {/* Divider */}
      <div className="border-t border-white/[0.06] pt-3 flex items-center gap-2">
        {onPromote && stage !== 'production' && (
          <Button size="sm" onClick={onPromote} icon={<ArrowRight className="w-3.5 h-3.5" />}>
            Promote
          </Button>
        )}
        <Button size="sm" variant="ghost" onClick={onDetails} icon={<Eye className="w-3.5 h-3.5" />}>
          Details
        </Button>
        {onArchive && (
          <Button size="sm" variant="ghost" onClick={onArchive} icon={<Archive className="w-3.5 h-3.5" />}>
            Archive
          </Button>
        )}
        {onDelete && (
          <Button size="sm" variant="ghost" onClick={onDelete} icon={<Trash2 className="w-3.5 h-3.5 text-red-500" />}>
            Delete
          </Button>
        )}
      </div>
    </motion.div>
  )
}
