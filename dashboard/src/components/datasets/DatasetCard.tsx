import { useState } from 'react'
import { motion } from 'framer-motion'
import {
  FileText, Eye, Download, Copy, Trash2,
  FileJson, FileSpreadsheet, FileArchive, Clock,
} from 'lucide-react'
import Card from '@/components/ui/Card'
import Badge from '@/components/ui/Badge'
import type { Dataset } from '@/api/datasets'

interface DatasetCardProps {
  dataset: Dataset
  selected: boolean
  onSelect: (checked: boolean) => void
  onOpen: () => void
  onDelete: () => void
  onDownload?: () => void
  onDuplicate?: () => void
  tags?: string[]
}

const FORMAT_ICON: Record<string, React.ReactNode> = {
  json: <FileJson className="w-5 h-5" />,
  jsonl: <FileJson className="w-5 h-5" />,
  csv: <FileSpreadsheet className="w-5 h-5" />,
  parquet: <FileArchive className="w-5 h-5" />,
}

const FORMAT_COLOR: Record<string, string> = {
  json: 'bg-amber-500/20 text-amber-400',
  jsonl: 'bg-purple-500/20 text-purple-400',
  csv: 'bg-emerald-500/20 text-emerald-400',
  parquet: 'bg-blue-500/20 text-blue-400',
}

const FORMAT_BADGE_VARIANT: Record<string, 'success' | 'info' | 'warning' | 'purple' | 'default'> = {
  json: 'warning',
  jsonl: 'purple',
  csv: 'success',
  parquet: 'info',
}

function formatRelativeTime(dateStr: string): string {
  const date = new Date(dateStr)
  const now = new Date()
  const diffMs = now.getTime() - date.getTime()
  const diffSec = Math.floor(diffMs / 1000)
  const diffMin = Math.floor(diffSec / 60)
  const diffHours = Math.floor(diffMin / 60)
  const diffDays = Math.floor(diffHours / 24)

  if (diffSec < 60) return 'just now'
  if (diffMin < 60) return `${diffMin}m ago`
  if (diffHours < 24) return `${diffHours}h ago`
  if (diffDays < 7) return `${diffDays}d ago`
  if (diffDays < 30) return `${Math.floor(diffDays / 7)}w ago`
  return date.toLocaleDateString()
}

function getQualityColor(format: string): string {
  const known = ['json', 'jsonl', 'csv', 'parquet']
  if (known.includes(format.toLowerCase())) return 'bg-emerald-500'
  return 'bg-amber-500'
}

export default function DatasetCard({
  dataset,
  selected,
  onSelect,
  onOpen,
  onDelete,
  onDownload,
  onDuplicate,
  tags,
}: DatasetCardProps) {
  const [hovered, setHovered] = useState(false)

  const fmt = dataset.format.toLowerCase()
  const iconBg = FORMAT_COLOR[fmt] ?? 'bg-white/[0.06] text-gray-500'
  const icon = FORMAT_ICON[fmt] ?? <FileText className="w-5 h-5" />
  const badgeVariant = FORMAT_BADGE_VARIANT[fmt] ?? 'default'
  const displayTags = tags ?? dataset.tags ?? []

  return (
    <Card
      hover
      padding="none"
      className="relative group"
    >
      <div
        onMouseEnter={() => setHovered(true)}
        onMouseLeave={() => setHovered(false)}
      >
        {/* Checkbox */}
        <div className="absolute top-3 left-3 z-10">
          <input
            type="checkbox"
            checked={selected}
            onChange={(e) => onSelect(e.target.checked)}
            className="w-4 h-4 rounded-md border-white/15 text-brand-500 focus:ring-brand-500
                       cursor-pointer transition-opacity duration-200
                       opacity-0 group-hover:opacity-100 data-[checked]:opacity-100"
            style={{ opacity: selected ? 1 : undefined }}
          />
        </div>

        {/* Quality dot */}
        <div className="absolute top-3 right-3">
          <span
            className={`block w-2 h-2 rounded-full ${getQualityColor(dataset.format)}`}
            title={`Format: ${dataset.format}`}
          />
        </div>

        {/* Card body - clickable */}
        <button
          type="button"
          onClick={onOpen}
          className="w-full text-left p-5 pb-3 focus:outline-none"
        >
          {/* File icon */}
          <div className={`w-10 h-10 rounded-xl ${iconBg} flex items-center justify-center mb-3`}>
            {icon}
          </div>

          {/* Filename */}
          <p className="text-sm font-semibold text-white truncate mb-1" title={dataset.filename}>
            {dataset.filename}
          </p>

          {/* Meta row */}
          <div className="flex items-center gap-2 flex-wrap mb-2">
            <Badge variant={badgeVariant}>{dataset.format.toUpperCase()}</Badge>
            <span className="text-xs text-gray-500">
              {dataset.rows.toLocaleString()} rows
            </span>
            <span className="text-xs text-gray-400">&middot;</span>
            <span className="text-xs text-gray-500">{dataset.size}</span>
          </div>

          {/* Tags */}
          {displayTags.length > 0 && (
            <div className="flex flex-wrap gap-1 mb-2">
              {displayTags.slice(0, 4).map((tag) => (
                <span
                  key={tag}
                  className="inline-block px-2 py-0.5 rounded-full text-[10px] font-medium bg-white/[0.06] text-gray-400"
                >
                  {tag}
                </span>
              ))}
              {displayTags.length > 4 && (
                <span className="inline-block px-2 py-0.5 rounded-full text-[10px] font-medium bg-white/[0.06] text-gray-500">
                  +{displayTags.length - 4}
                </span>
              )}
            </div>
          )}

          {/* Upload date */}
          <div className="flex items-center gap-1 text-xs text-gray-400">
            <Clock className="w-3 h-3" />
            {formatRelativeTime(dataset.uploaded_at)}
          </div>
        </button>

        {/* Hover actions */}
        <motion.div
          initial={false}
          animate={{ opacity: hovered ? 1 : 0, y: hovered ? 0 : 4 }}
          transition={{ duration: 0.15 }}
          className="flex items-center gap-1 px-5 pb-4 pointer-events-none"
          style={{ pointerEvents: hovered ? 'auto' : 'none' }}
        >
          <button
            type="button"
            onClick={(e) => { e.stopPropagation(); onOpen() }}
            className="p-1.5 rounded-lg text-gray-400 hover:text-brand-500 hover:bg-brand-500/10 transition-colors"
            title="Open"
          >
            <Eye className="w-4 h-4" />
          </button>
          {onDownload && (
            <button
              type="button"
              onClick={(e) => { e.stopPropagation(); onDownload() }}
              className="p-1.5 rounded-lg text-gray-400 hover:text-blue-500 hover:bg-blue-500/10 transition-colors"
              title="Download"
            >
              <Download className="w-4 h-4" />
            </button>
          )}
          {onDuplicate && (
            <button
              type="button"
              onClick={(e) => { e.stopPropagation(); onDuplicate() }}
              className="p-1.5 rounded-lg text-gray-400 hover:text-purple-500 hover:bg-purple-500/10 transition-colors"
              title="Duplicate"
            >
              <Copy className="w-4 h-4" />
            </button>
          )}
          <button
            type="button"
            onClick={(e) => { e.stopPropagation(); onDelete() }}
            className="p-1.5 rounded-lg text-gray-400 hover:text-red-500 hover:bg-red-500/10 transition-colors"
            title="Delete"
          >
            <Trash2 className="w-4 h-4" />
          </button>
        </motion.div>
      </div>
    </Card>
  )
}
