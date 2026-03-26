import { motion } from 'framer-motion'
import { BarChart3, Columns3, Rows3, FileType2, Sparkles } from 'lucide-react'
import Card from '@/components/ui/Card'
import Badge from '@/components/ui/Badge'
import Spinner from '@/components/ui/Spinner'
import ColumnProfile from '@/components/datasets/ColumnProfile'
import { useDatasetStats } from '@/api/datasets'

interface DataProfileGridProps {
  filename: string
}

function qualityLabel(pct: number): { text: string; variant: 'success' | 'warning' | 'error' } {
  if (pct >= 95) return { text: 'Excellent', variant: 'success' }
  if (pct >= 80) return { text: 'Good', variant: 'warning' }
  return { text: 'Needs Attention', variant: 'error' }
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

const FORMAT_LABELS: Record<string, { label: string; variant: 'success' | 'info' | 'warning' | 'default' | 'purple' }> = {
  alpaca: { label: 'Alpaca', variant: 'success' },
  sharegpt: { label: 'ShareGPT', variant: 'purple' },
  preference: { label: 'Preference', variant: 'info' },
  raw_text: { label: 'Raw Text', variant: 'default' },
  ner: { label: 'NER', variant: 'warning' },
  custom: { label: 'Custom', variant: 'default' },
}

export default function DataProfileGrid({ filename }: DataProfileGridProps) {
  const { data: stats, isLoading } = useDatasetStats(filename)

  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-16">
        <Spinner size="lg" />
      </div>
    )
  }

  if (!stats) {
    return (
      <div className="text-center py-16 text-sm text-gray-500">
        Failed to load dataset statistics.
      </div>
    )
  }

  // Compute overall quality
  const avgQuality =
    stats.columns.length > 0
      ? stats.columns.reduce((sum, c) => {
          const q = c.total > 0 ? (c.non_null / c.total) * 100 : 0
          return sum + q
        }, 0) / stats.columns.length
      : 0

  const quality = qualityLabel(avgQuality)

  return (
    <div className="space-y-6">
      {/* Summary cards */}
      <div className="grid grid-cols-2 lg:grid-cols-5 gap-3">
        {/* Overall quality */}
        <Card padding="sm" className="col-span-2 lg:col-span-1">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl bg-brand-gradient-subtle flex items-center justify-center text-brand-500 shrink-0">
              <Sparkles className="w-5 h-5" />
            </div>
            <div>
              <p className="text-xs text-gray-500">Quality</p>
              <div className="flex items-center gap-2">
                <span className="text-lg font-semibold text-white">
                  {avgQuality.toFixed(0)}%
                </span>
                <Badge variant={quality.variant}>{quality.text}</Badge>
              </div>
            </div>
          </div>
        </Card>

        {/* Total rows */}
        <Card padding="sm">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl bg-blue-500/10 flex items-center justify-center text-blue-500 shrink-0">
              <Rows3 className="w-5 h-5" />
            </div>
            <div>
              <p className="text-xs text-gray-500">Rows</p>
              <p className="text-lg font-semibold text-white">
                {stats.total_rows.toLocaleString()}
              </p>
            </div>
          </div>
        </Card>

        {/* Columns */}
        <Card padding="sm">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl bg-purple-500/10 flex items-center justify-center text-purple-500 shrink-0">
              <Columns3 className="w-5 h-5" />
            </div>
            <div>
              <p className="text-xs text-gray-500">Columns</p>
              <p className="text-lg font-semibold text-white">
                {stats.columns.length}
              </p>
            </div>
          </div>
        </Card>

        {/* File format */}
        <Card padding="sm">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl bg-amber-500/10 flex items-center justify-center text-amber-500 shrink-0">
              <FileType2 className="w-5 h-5" />
            </div>
            <div>
              <p className="text-xs text-gray-500">Format</p>
              <p className="text-sm font-semibold text-white uppercase">
                {stats.format}
              </p>
            </div>
          </div>
        </Card>

        {/* Detected format */}
        <Card padding="sm">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl bg-emerald-500/10 flex items-center justify-center text-emerald-500 shrink-0">
              <BarChart3 className="w-5 h-5" />
            </div>
            <div>
              <p className="text-xs text-gray-500">Detected</p>
              {stats.detected_format && FORMAT_LABELS[stats.detected_format] ? (
                <Badge variant={FORMAT_LABELS[stats.detected_format].variant}>
                  {FORMAT_LABELS[stats.detected_format].label}
                </Badge>
              ) : (
                <p className="text-sm font-medium text-gray-500">-</p>
              )}
            </div>
          </div>
        </Card>
      </div>

      {/* File size info */}
      <p className="text-xs text-gray-400">
        File size: {formatBytes(stats.size_bytes)}
      </p>

      {/* Column profile grid */}
      {stats.columns.length > 0 ? (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          {stats.columns.map((col, i) => (
            <motion.div
              key={col.name}
              initial={{ opacity: 0, y: 12 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.25, delay: i * 0.04 }}
            >
              <ColumnProfile stat={col} totalRows={stats.total_rows} />
            </motion.div>
          ))}
        </div>
      ) : (
        <div className="text-center py-8 text-sm text-gray-500">
          No column statistics available.
        </div>
      )}
    </div>
  )
}
