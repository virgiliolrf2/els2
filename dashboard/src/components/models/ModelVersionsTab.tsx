import { motion } from 'framer-motion'
import { GitBranch, ArrowUpCircle, Clock, BarChart3 } from 'lucide-react'
import Card from '@/components/ui/Card'
import Badge from '@/components/ui/Badge'
import Button from '@/components/ui/Button'
import Spinner from '@/components/ui/Spinner'
import { useModelVersions, usePromoteModel } from '@/api/registry'

interface ModelVersionsTabProps {
  modelId: number
}

const stageBadgeVariant: Record<string, 'default' | 'success' | 'warning' | 'error' | 'info' | 'purple'> = {
  draft: 'default',
  staging: 'warning',
  production: 'success',
  archived: 'error',
}

function formatTimestamp(ts: number): string {
  return new Date(ts * 1000).toLocaleDateString('en-US', {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function formatMetricValue(value: number): string {
  if (Math.abs(value) >= 1000) return value.toLocaleString('en-US', { maximumFractionDigits: 2 })
  if (Math.abs(value) < 0.001) return value.toExponential(3)
  return value.toFixed(4)
}

export default function ModelVersionsTab({ modelId }: ModelVersionsTabProps) {
  const { data, isLoading } = useModelVersions(modelId)
  const promote = usePromoteModel()

  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-20">
        <Spinner size="lg" />
      </div>
    )
  }

  const versions = data?.versions ?? []

  if (versions.length === 0) {
    return (
      <Card padding="lg">
        <div className="text-center text-gray-400 py-10">
          <GitBranch className="w-8 h-8 mx-auto mb-2 opacity-50" />
          <p className="text-sm">No versions found for this model.</p>
        </div>
      </Card>
    )
  }

  const productionVersion = versions.find((v) => v.stage === 'production')

  function handleRollback(versionId: number) {
    promote.mutate({ id: versionId, stage: 'production' })
  }

  return (
    <motion.div
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.3 }}
      className="space-y-0"
    >
      {/* Model name header */}
      {data?.name && (
        <div className="mb-6">
          <h3 className="text-sm font-semibold text-gray-700 flex items-center gap-2">
            <GitBranch className="w-4 h-4 text-brand-500" />
            Version History &mdash; {data.name}
          </h3>
        </div>
      )}

      {/* Timeline */}
      <div className="relative">
        {/* Vertical timeline line */}
        <div className="absolute left-5 top-4 bottom-4 w-px bg-gradient-to-b from-brand-300 via-brand-200 to-gray-200" />

        <div className="space-y-4">
          {versions.map((version, index) => {
            const isProduction = version.stage === 'production'
            const isLatest = index === 0
            const metricEntries = Object.entries(version.metrics ?? {}).slice(0, 4)
            const variant = stageBadgeVariant[version.stage] ?? 'default'

            return (
              <motion.div
                key={version.id}
                initial={{ opacity: 0, x: -12 }}
                animate={{ opacity: 1, x: 0 }}
                transition={{ delay: index * 0.06 }}
                className="relative pl-12"
              >
                {/* Timeline dot */}
                <div
                  className={`
                    absolute left-3 top-5 w-4 h-4 rounded-full border-2 border-white shadow-sm z-10
                    ${isProduction
                      ? 'bg-emerald-500'
                      : isLatest
                        ? 'bg-brand-500'
                        : 'bg-gray-300'
                    }
                  `}
                />

                <Card
                  padding="md"
                  className={
                    isProduction
                      ? 'ring-2 ring-emerald-200 border-emerald-200'
                      : ''
                  }
                >
                  <div className="flex flex-col sm:flex-row sm:items-start sm:justify-between gap-3">
                    {/* Version info */}
                    <div className="flex-1 min-w-0">
                      <div className="flex items-center gap-2 mb-1">
                        <span className="text-base font-semibold font-mono text-gray-900">
                          v{version.version}
                        </span>
                        <Badge variant={variant} dot={isProduction}>
                          {version.stage}
                        </Badge>
                        {isLatest && (
                          <Badge variant="info">Latest</Badge>
                        )}
                      </div>

                      {version.description && (
                        <p className="text-sm text-gray-500 mt-1 mb-2">
                          {version.description}
                        </p>
                      )}

                      {/* Metrics summary */}
                      {metricEntries.length > 0 && (
                        <div className="flex flex-wrap items-center gap-3 mt-2">
                          {metricEntries.map(([key, value]) => (
                            <div
                              key={key}
                              className="flex items-center gap-1.5 text-xs text-gray-500"
                            >
                              <BarChart3 className="w-3 h-3" />
                              <span className="text-gray-400">{key.replace(/_/g, ' ')}:</span>
                              <span className="font-mono text-gray-700 font-medium">
                                {formatMetricValue(value)}
                              </span>
                            </div>
                          ))}
                        </div>
                      )}

                      {/* Date */}
                      <div className="flex items-center gap-1.5 mt-2 text-xs text-gray-400">
                        <Clock className="w-3 h-3" />
                        {formatTimestamp(version.created_at)}
                      </div>
                    </div>

                    {/* Actions */}
                    <div className="flex items-center gap-2 shrink-0">
                      {!isProduction && productionVersion && (
                        <Button
                          size="sm"
                          variant="secondary"
                          icon={<ArrowUpCircle className="w-3.5 h-3.5" />}
                          loading={promote.isPending && promote.variables?.id === version.id}
                          onClick={() => handleRollback(version.id)}
                        >
                          Promote to Production
                        </Button>
                      )}
                      {!isProduction && !productionVersion && (
                        <Button
                          size="sm"
                          icon={<ArrowUpCircle className="w-3.5 h-3.5" />}
                          loading={promote.isPending && promote.variables?.id === version.id}
                          onClick={() => handleRollback(version.id)}
                        >
                          Set as Production
                        </Button>
                      )}
                    </div>
                  </div>
                </Card>
              </motion.div>
            )
          })}
        </div>
      </div>
    </motion.div>
  )
}
