import { AlertTriangle } from 'lucide-react'
import Card from '@/components/ui/Card'
import Badge from '@/components/ui/Badge'
import type { ColumnStat } from '@/api/datasets'

interface ColumnProfileProps {
  stat: ColumnStat
  totalRows: number
}

function qualityColor(pct: number): string {
  if (pct >= 95) return 'bg-emerald-500'
  if (pct >= 80) return 'bg-amber-500'
  return 'bg-red-500'
}

function qualityBg(pct: number): string {
  if (pct >= 95) return 'bg-emerald-500/20'
  if (pct >= 80) return 'bg-amber-500/20'
  return 'bg-red-500/20'
}

function qualityText(pct: number): string {
  if (pct >= 95) return 'text-emerald-400'
  if (pct >= 80) return 'text-amber-400'
  return 'text-red-400'
}

export default function ColumnProfile({ stat, totalRows }: ColumnProfileProps) {
  const qualityPct = stat.total > 0 ? (stat.non_null / stat.total) * 100 : 0
  const nullPct = stat.total > 0 ? (stat.null_count / stat.total) * 100 : 0
  const uniquePct = stat.total > 0 ? (stat.unique / stat.total) * 100 : 0
  const isNumeric = stat.type === 'numeric'

  return (
    <Card padding="md" className="space-y-3">
      {/* Header */}
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <p className="text-sm font-semibold text-white font-mono truncate" title={stat.name}>
            {stat.name}
          </p>
        </div>
        <Badge variant={isNumeric ? 'info' : 'default'}>
          {stat.type}
        </Badge>
      </div>

      {/* Quality bar */}
      <div className="space-y-1.5">
        <div className="flex items-center justify-between text-xs">
          <span className="text-gray-500">Quality</span>
          <span className={`font-medium ${qualityText(qualityPct)}`}>
            {qualityPct.toFixed(1)}%
          </span>
        </div>
        <div className={`h-2 rounded-full ${qualityBg(qualityPct)} overflow-hidden`}>
          <div
            className={`h-full rounded-full transition-all duration-500 ${qualityColor(qualityPct)}`}
            style={{ width: `${Math.min(qualityPct, 100)}%` }}
          />
        </div>
      </div>

      {/* Stats grid */}
      <div className="grid grid-cols-2 gap-3 text-xs">
        <div className="space-y-0.5">
          <span className="text-gray-500">Non-null</span>
          <p className="font-medium text-white">
            {stat.non_null.toLocaleString()}{' '}
            <span className="text-gray-400">/ {stat.total.toLocaleString()}</span>
          </p>
        </div>
        <div className="space-y-0.5">
          <span className="text-gray-500">Unique</span>
          <p className="font-medium text-white">
            {stat.unique.toLocaleString()}
          </p>
        </div>
        {isNumeric ? (
          <>
            <div className="space-y-0.5">
              <span className="text-gray-500">Mean</span>
              <p className="font-medium text-white">
                {stat.mean !== undefined ? stat.mean.toFixed(2) : '-'}
              </p>
            </div>
            <div className="space-y-0.5">
              <span className="text-gray-500">Range</span>
              <p className="font-medium text-white">
                {stat.min_val !== undefined && stat.max_val !== undefined
                  ? `${stat.min_val.toFixed(1)} - ${stat.max_val.toFixed(1)}`
                  : '-'}
              </p>
            </div>
          </>
        ) : (
          <>
            <div className="space-y-0.5">
              <span className="text-gray-500">Avg Length</span>
              <p className="font-medium text-white">
                {stat.avg_length.toFixed(1)}
              </p>
            </div>
            <div className="space-y-0.5">
              <span className="text-gray-500">Length Range</span>
              <p className="font-medium text-white">
                {stat.min_length} - {stat.max_length}
              </p>
            </div>
          </>
        )}
      </div>

      {/* Mini distribution bars */}
      <div className="space-y-1.5 pt-1">
        <div className="flex items-center gap-2 text-xs">
          <span className="text-gray-400 w-14 shrink-0">Fill</span>
          <div className="flex-1 h-1.5 rounded-full bg-white/[0.06] overflow-hidden">
            <div
              className="h-full rounded-full bg-emerald-400 transition-all duration-500"
              style={{ width: `${qualityPct}%` }}
            />
          </div>
          <span className="text-gray-500 w-10 text-right">{qualityPct.toFixed(0)}%</span>
        </div>
        <div className="flex items-center gap-2 text-xs">
          <span className="text-gray-400 w-14 shrink-0">Unique</span>
          <div className="flex-1 h-1.5 rounded-full bg-white/[0.06] overflow-hidden">
            <div
              className="h-full rounded-full bg-blue-400 transition-all duration-500"
              style={{ width: `${Math.min(uniquePct, 100)}%` }}
            />
          </div>
          <span className="text-gray-500 w-10 text-right">{uniquePct.toFixed(0)}%</span>
        </div>
      </div>

      {/* Null warning */}
      {nullPct > 5 && (
        <div className="flex items-center gap-1.5 text-xs text-amber-400 bg-amber-500/10 rounded-lg px-2.5 py-1.5">
          <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
          <span>{nullPct.toFixed(1)}% null values</span>
        </div>
      )}
    </Card>
  )
}
