import { useEffect } from 'react'
import { motion } from 'framer-motion'
import { GitCompareArrows, Trophy, Tag, Settings, BarChart3 } from 'lucide-react'
import Modal from '@/components/ui/Modal'
import Badge from '@/components/ui/Badge'
import Spinner from '@/components/ui/Spinner'
import Card from '@/components/ui/Card'
import { useCompareModels } from '@/api/registry'
import type { CompareResult } from '@/api/registry'

interface ModelCompareModalProps {
  open: boolean
  onClose: () => void
  modelIds: number[]
}

const stageBadgeVariant: Record<string, 'default' | 'success' | 'warning' | 'error' | 'info' | 'purple'> = {
  draft: 'default',
  staging: 'warning',
  production: 'success',
  archived: 'error',
}

function formatMetricValue(value: number | undefined): string {
  if (value === undefined || value === null) return '-'
  if (Math.abs(value) >= 1000) return value.toLocaleString('en-US', { maximumFractionDigits: 2 })
  if (Math.abs(value) < 0.0001) return value.toExponential(3)
  if (Math.abs(value) < 1) return value.toFixed(4)
  return value.toFixed(2)
}

/** Determine if lower is better for common metrics. */
function isLowerBetter(metricKey: string): boolean {
  const lower = metricKey.toLowerCase()
  return lower.includes('loss') || lower.includes('error') || lower.includes('perplexity')
}

/** Find the best value index for a metric row. */
function findBestIndex(
  models: CompareResult['models'],
  metricKey: string,
): number | null {
  const values = models.map((m) => m.metrics[metricKey])
  const defined = values.filter((v) => v !== undefined && v !== null) as number[]
  if (defined.length < 2) return null

  const lowerBetter = isLowerBetter(metricKey)
  const bestValue = lowerBetter ? Math.min(...defined) : Math.max(...defined)
  return values.findIndex((v) => v === bestValue)
}

/** Collect differing config keys across models. */
function getConfigDiffs(models: CompareResult['models']): string[] {
  const allKeys = new Set<string>()
  models.forEach((m) => {
    Object.keys(m.config).forEach((k) => allKeys.add(k))
  })

  const diffKeys: string[] = []
  for (const key of allKeys) {
    const values = models.map((m) => JSON.stringify(m.config[key] ?? null))
    const unique = new Set(values)
    if (unique.size > 1) {
      diffKeys.push(key)
    }
  }
  return diffKeys.sort()
}

function formatConfigValue(value: unknown): string {
  if (value === null || value === undefined) return '-'
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

export default function ModelCompareModal({ open, onClose, modelIds }: ModelCompareModalProps) {
  const compare = useCompareModels()

  useEffect(() => {
    if (open && modelIds.length >= 2) {
      compare.mutate(modelIds)
    }
  }, [open, modelIds]) // eslint-disable-line react-hooks/exhaustive-deps

  const result = compare.data

  return (
    <Modal open={open} onClose={onClose} title="Compare Models" size="lg">
      {compare.isPending && (
        <div className="flex flex-col items-center justify-center py-16">
          <Spinner size="lg" />
          <p className="text-sm text-gray-400 mt-4">Comparing {modelIds.length} models...</p>
        </div>
      )}

      {compare.isError && (
        <div className="text-center py-10">
          <GitCompareArrows className="w-8 h-8 mx-auto mb-3 text-red-300" />
          <p className="text-sm text-red-500">
            {compare.error?.message ?? 'Failed to compare models.'}
          </p>
        </div>
      )}

      {result && (
        <motion.div
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          className="space-y-6 max-h-[70vh] overflow-y-auto pr-1"
        >
          {/* Model Headers */}
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-white/[0.06]">
                  <th className="text-left py-3 pr-4 text-xs font-semibold text-gray-500 uppercase tracking-wider w-32">
                    Model
                  </th>
                  {result.models.map((m) => (
                    <th key={m.id} className="text-left py-3 px-3">
                      <div className="space-y-1">
                        <p className="text-sm font-semibold text-white">{m.name}</p>
                        <div className="flex items-center gap-1.5">
                          <Badge variant="purple">v{m.version}</Badge>
                          <Badge variant={stageBadgeVariant[m.stage] ?? 'default'} dot>
                            {m.stage}
                          </Badge>
                        </div>
                      </div>
                    </th>
                  ))}
                </tr>
              </thead>
            </table>
          </div>

          {/* Metrics Comparison */}
          {result.metric_keys.length > 0 && (
            <Card padding="none">
              <div className="px-5 py-3 border-b border-white/[0.06] flex items-center gap-2">
                <BarChart3 className="w-4 h-4 text-brand-500" />
                <h3 className="text-sm font-semibold text-gray-300">Metrics</h3>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="bg-white/[0.03]">
                      <th className="text-left px-5 py-2.5 text-xs font-medium text-gray-500 uppercase tracking-wider w-40">
                        Metric
                      </th>
                      {result.models.map((m) => (
                        <th
                          key={m.id}
                          className="text-right px-5 py-2.5 text-xs font-medium text-gray-500 uppercase tracking-wider"
                        >
                          {m.name}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-white/[0.03]">
                    {result.metric_keys.map((metricKey) => {
                      const bestIdx = findBestIndex(result.models, metricKey)
                      return (
                        <tr key={metricKey} className="hover:bg-white/[0.06] transition-colors">
                          <td className="px-5 py-3 text-gray-400 font-medium">
                            {metricKey.replace(/_/g, ' ')}
                          </td>
                          {result.models.map((m, idx) => {
                            const isBest = bestIdx === idx
                            const value = m.metrics[metricKey]
                            return (
                              <td
                                key={m.id}
                                className={`
                                  px-5 py-3 text-right font-mono
                                  ${isBest
                                    ? 'text-emerald-400 font-semibold bg-emerald-500/10'
                                    : 'text-gray-300'
                                  }
                                `}
                              >
                                <div className="flex items-center justify-end gap-1.5">
                                  {isBest && <Trophy className="w-3 h-3 text-emerald-500" />}
                                  {formatMetricValue(value)}
                                </div>
                              </td>
                            )
                          })}
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            </Card>
          )}

          {/* Config Diff */}
          {(() => {
            const diffKeys = getConfigDiffs(result.models)
            if (diffKeys.length === 0) return null
            return (
              <Card padding="none">
                <div className="px-5 py-3 border-b border-white/[0.06] flex items-center gap-2">
                  <Settings className="w-4 h-4 text-gray-400" />
                  <h3 className="text-sm font-semibold text-gray-300">Configuration Differences</h3>
                  <Badge variant="default">{diffKeys.length}</Badge>
                </div>
                <div className="overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead>
                      <tr className="bg-white/[0.03]">
                        <th className="text-left px-5 py-2.5 text-xs font-medium text-gray-500 uppercase tracking-wider w-40">
                          Config Key
                        </th>
                        {result.models.map((m) => (
                          <th
                            key={m.id}
                            className="text-left px-5 py-2.5 text-xs font-medium text-gray-500 uppercase tracking-wider"
                          >
                            {m.name}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-white/[0.03]">
                      {diffKeys.map((key) => (
                        <tr key={key} className="hover:bg-white/[0.06] transition-colors">
                          <td className="px-5 py-3 text-gray-400 font-medium">
                            {key.replace(/_/g, ' ')}
                          </td>
                          {result.models.map((m) => (
                            <td key={m.id} className="px-5 py-3 text-gray-300 font-mono text-xs">
                              {formatConfigValue(m.config[key])}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </Card>
            )
          })()}

          {/* Tags Comparison */}
          <Card padding="none">
            <div className="px-5 py-3 border-b border-white/[0.06] flex items-center gap-2">
              <Tag className="w-4 h-4 text-gray-400" />
              <h3 className="text-sm font-semibold text-gray-300">Tags</h3>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="bg-white/[0.03]">
                    {result.models.map((m) => (
                      <th
                        key={m.id}
                        className="text-left px-5 py-2.5 text-xs font-medium text-gray-500 uppercase tracking-wider"
                      >
                        {m.name}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    {result.models.map((m) => (
                      <td key={m.id} className="px-5 py-3 align-top">
                        <div className="flex flex-wrap gap-1.5">
                          {m.tags.length > 0 ? (
                            m.tags.map((tag) => (
                              <Badge key={tag} variant="purple">
                                {tag}
                              </Badge>
                            ))
                          ) : (
                            <span className="text-xs text-gray-400">No tags</span>
                          )}
                        </div>
                      </td>
                    ))}
                  </tr>
                </tbody>
              </table>
            </div>
          </Card>
        </motion.div>
      )}
    </Modal>
  )
}
