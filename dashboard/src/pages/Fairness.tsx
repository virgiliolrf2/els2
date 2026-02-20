import { useState } from 'react'
import {
  Scale, Plus, FileText, CheckCircle, XCircle,
} from 'lucide-react'
import { motion } from 'framer-motion'
import PageShell from '@/components/layout/PageShell'
import Card from '@/components/ui/Card'
import Button from '@/components/ui/Button'
import Modal from '@/components/ui/Modal'
import Spinner from '@/components/ui/Spinner'
import EmptyState from '@/components/ui/EmptyState'
import Toast from '@/components/ui/Toast'
import FairnessGauge from '@/components/fairness/FairnessGauge'
import { useToast } from '@/hooks/useToast'
import { slideIn } from '@/utils/animations'
import {
  useFairnessReports, useCreateFairnessReport,
  useModelCard, type FairnessReport,
} from '@/api/fairness'
import { useRegistryModels } from '@/api/registry'

const METRIC_LABELS: Record<string, string> = {
  demographic_parity: 'Demographic Parity',
  disparate_impact: 'Disparate Impact',
  equal_opportunity_difference: 'Equal Opportunity Diff',
  equalized_odds: 'Equalized Odds',
  statistical_parity_difference: 'Statistical Parity Diff',
  theil_index: 'Theil Index',
}

export default function Fairness() {
  const { data: reports = [], isLoading } = useFairnessReports()
  const { data: registryModels = [] } = useRegistryModels()
  const createReport = useCreateFairnessReport()
  const { toast, showSuccess, showError } = useToast()

  const [showCreate, setShowCreate] = useState(false)
  const [selectedReportId, setSelectedReportId] = useState<number | null>(null)
  const [showModelCard, setShowModelCard] = useState<number | null>(null)
  const [selectedModel, setSelectedModel] = useState<number | null>(null)

  // Auto-select first report
  const activeReportId = selectedReportId ?? (reports.length > 0 ? reports[0].id : null)
  const activeReport = reports.find((r) => r.id === activeReportId) || null
  const { data: modelCard } = useModelCard(showModelCard || 0)

  const handleCreate = () => {
    if (!selectedModel) return
    createReport.mutate(
      { model_id: selectedModel },
      {
        onSuccess: () => {
          setShowCreate(false)
          setSelectedModel(null)
          showSuccess('Fairness report generated')
        },
        onError: (err) => showError(err.message),
      },
    )
  }

  const d = activeReport?.report_data

  if (isLoading) {
    return (
      <PageShell title="Fairness & Bias" subtitle="Evaluate model fairness and generate model cards.">
        <div className="flex items-center justify-center py-32"><Spinner size="lg" /></div>
      </PageShell>
    )
  }

  return (
    <PageShell
      title="Fairness & Bias"
      subtitle="Evaluate model fairness and generate model cards."
      action={
        <Button icon={<Plus className="w-4 h-4" />} onClick={() => setShowCreate(true)}>
          New Report
        </Button>
      }
    >
      <Toast toast={toast} />

      {reports.length === 0 ? (
        <EmptyState
          icon={<Scale className="w-7 h-7" />}
          title="No fairness reports yet"
          description="Run a fairness evaluation on a model to check for bias and generate a model card."
          action={{ label: 'New Report', onClick: () => setShowCreate(true) }}
        />
      ) : (
        <>
          {/* Report selector tabs */}
          <motion.div {...slideIn(0)} className="flex items-center gap-2 mb-6 overflow-x-auto pb-1">
            {reports.map((report) => (
              <button
                key={report.id}
                onClick={() => setSelectedReportId(report.id)}
                className={`px-4 py-2 rounded-xl text-sm font-medium transition-all whitespace-nowrap ${
                  activeReportId === report.id
                    ? 'bg-brand-50 text-brand-700 border border-brand-200'
                    : 'bg-gray-100 text-gray-600 hover:bg-gray-200 border border-transparent'
                }`}
              >
                {report.model_name || `Model #${report.model_id}`}
                {report.report_data?.passes_four_fifths_rule ? (
                  <CheckCircle className="w-3 h-3 inline ml-1 text-emerald-500" />
                ) : (
                  <XCircle className="w-3 h-3 inline ml-1 text-red-500" />
                )}
              </button>
            ))}
          </motion.div>

          {activeReport && d && (
            <div className="space-y-8">
              {/* Scorecard — 3 Gauges */}
              <motion.div {...slideIn(0.05)}>
                <Card className="!p-6">
                  <h3 className="text-sm font-semibold text-gray-900 mb-6">Pass / Fail Scorecard</h3>
                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-8 justify-items-center">
                    <FairnessGauge
                      label="4/5ths Rule"
                      value={d.disparate_impact ?? 0}
                      pass={d.passes_four_fifths_rule ?? false}
                      min={0}
                      max={1.2}
                    />
                    <FairnessGauge
                      label="Demographic Parity"
                      value={1 - Math.abs(d.demographic_parity ?? 0)}
                      pass={d.passes_demographic_parity ?? false}
                      min={0}
                      max={1}
                    />
                    <FairnessGauge
                      label="Equalized Odds"
                      value={1 - Math.abs(d.equalized_odds ?? 0)}
                      pass={d.passes_equalized_odds ?? false}
                      min={0}
                      max={1}
                    />
                  </div>
                </Card>
              </motion.div>

              {/* Bias Metrics with Zone Bars */}
              <motion.div {...slideIn(0.1)}>
                <Card className="!p-6">
                  <h3 className="text-sm font-semibold text-gray-900 mb-4">Bias Metrics</h3>
                  <div className="space-y-4">
                    {Object.entries(METRIC_LABELS).map(([key, label]) => {
                      const val = d[key as keyof typeof d] as number | undefined
                      if (val == null) return null

                      // Determine bar fill and zone color
                      const absVal = Math.abs(val)
                      const maxRange = key === 'disparate_impact' ? 1.5 : key === 'theil_index' ? 0.5 : 0.3
                      const pct = Math.min((absVal / maxRange) * 100, 100)
                      const isGood = key === 'disparate_impact'
                        ? val >= 0.8 && val <= 1.25
                        : absVal < 0.1
                      const barColor = isGood ? 'bg-emerald-500' : absVal < 0.2 ? 'bg-amber-500' : 'bg-red-500'

                      return (
                        <div key={key}>
                          <div className="flex items-center justify-between mb-1">
                            <span className="text-xs font-medium text-gray-600">{label}</span>
                            <span className="text-xs font-mono text-gray-500">{val.toFixed(4)}</span>
                          </div>
                          <div className="h-2.5 bg-gray-100 rounded-full overflow-hidden">
                            <div
                              className={`h-full rounded-full transition-all duration-500 ${barColor}`}
                              style={{ width: `${pct}%` }}
                            />
                          </div>
                        </div>
                      )
                    })}
                  </div>
                </Card>
              </motion.div>

              {/* Group Comparison Table */}
              {d.group_accuracies && (
                <motion.div {...slideIn(0.15)}>
                  <Card className="!p-6">
                    <h3 className="text-sm font-semibold text-gray-900 mb-4">Group Comparison</h3>
                    <div className="overflow-x-auto">
                      <table className="w-full text-sm">
                        <thead>
                          <tr className="border-b border-gray-200">
                            <th className="py-3 px-4 text-left text-xs font-semibold text-gray-500 uppercase">Metric</th>
                            <th className="py-3 px-4 text-right text-xs font-semibold text-gray-500 uppercase">Unprotected</th>
                            <th className="py-3 px-4 text-right text-xs font-semibold text-gray-500 uppercase">Protected</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-gray-100">
                          <tr>
                            <td className="py-3 px-4 font-medium text-gray-700">Accuracy</td>
                            <td className="py-3 px-4 text-right font-mono">{(d.group_accuracies.unprotected * 100).toFixed(1)}%</td>
                            <td className="py-3 px-4 text-right font-mono">{(d.group_accuracies.protected * 100).toFixed(1)}%</td>
                          </tr>
                          {d.group_positive_rates && (
                            <tr>
                              <td className="py-3 px-4 font-medium text-gray-700">Positive Rate</td>
                              <td className="py-3 px-4 text-right font-mono">{(d.group_positive_rates.unprotected * 100).toFixed(1)}%</td>
                              <td className="py-3 px-4 text-right font-mono">{(d.group_positive_rates.protected * 100).toFixed(1)}%</td>
                            </tr>
                          )}
                          {d.group_true_positive_rates && (
                            <tr>
                              <td className="py-3 px-4 font-medium text-gray-700">TPR (Recall)</td>
                              <td className="py-3 px-4 text-right font-mono">{(d.group_true_positive_rates.unprotected * 100).toFixed(1)}%</td>
                              <td className="py-3 px-4 text-right font-mono">{(d.group_true_positive_rates.protected * 100).toFixed(1)}%</td>
                            </tr>
                          )}
                          {d.group_false_positive_rates && (
                            <tr>
                              <td className="py-3 px-4 font-medium text-gray-700">FPR</td>
                              <td className="py-3 px-4 text-right font-mono">{(d.group_false_positive_rates.unprotected * 100).toFixed(1)}%</td>
                              <td className="py-3 px-4 text-right font-mono">{(d.group_false_positive_rates.protected * 100).toFixed(1)}%</td>
                            </tr>
                          )}
                        </tbody>
                      </table>
                    </div>
                  </Card>
                </motion.div>
              )}

              {/* Feature Importance */}
              {Object.keys(activeReport.feature_importance || {}).length > 0 && (
                <motion.div {...slideIn(0.2)}>
                  <Card className="!p-6">
                    <h3 className="text-sm font-semibold text-gray-900 mb-4">Feature Importance</h3>
                    <div className="space-y-2">
                      {Object.entries(activeReport.feature_importance)
                        .sort(([, a], [, b]) => b - a)
                        .map(([feat, score]) => (
                          <div key={feat} className="flex items-center gap-3">
                            <span className="text-sm text-gray-700 w-32 truncate">{feat}</span>
                            <div className="flex-1 h-2 bg-gray-100 rounded-full overflow-hidden">
                              <div
                                className="h-full bg-brand-500 rounded-full"
                                style={{ width: `${Math.round(score * 100)}%` }}
                              />
                            </div>
                            <span className="text-xs font-mono text-gray-500 w-12 text-right">
                              {(score * 100).toFixed(1)}%
                            </span>
                          </div>
                        ))}
                    </div>
                  </Card>
                </motion.div>
              )}

              {/* Model Card Button */}
              <motion.div {...slideIn(0.25)}>
                <Button
                  size="sm"
                  variant="secondary"
                  icon={<FileText className="w-3.5 h-3.5" />}
                  onClick={() => setShowModelCard(activeReport.id)}
                >
                  View Model Card
                </Button>
              </motion.div>
            </div>
          )}
        </>
      )}

      {/* Create Modal */}
      <Modal open={showCreate} onClose={() => setShowCreate(false)} title="New Fairness Report" size="sm">
        <div className="space-y-5 pt-1">
          <div>
            <label className="block text-[13px] font-semibold text-gray-700 mb-2">Select Model</label>
            {registryModels.length === 0 ? (
              <p className="text-sm text-gray-400">No models in registry. Register a model first.</p>
            ) : (
              <div className="space-y-2 max-h-48 overflow-y-auto">
                {registryModels.map((model) => (
                  <button
                    key={model.id}
                    onClick={() => setSelectedModel(model.id)}
                    className={`w-full text-left px-4 py-3 rounded-xl border-2 transition-all ${
                      selectedModel === model.id ? 'border-brand-500 bg-brand-50' : 'border-gray-200 hover:border-gray-300'
                    }`}
                  >
                    <span className="text-sm font-medium text-gray-900">{model.name}</span>
                    <span className="text-xs text-gray-400 ml-2">v{model.version} &middot; {model.stage}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
          <Button onClick={handleCreate} className="w-full" loading={createReport.isPending} disabled={!selectedModel} icon={<Scale className="w-4 h-4" />}>
            Generate Report
          </Button>
        </div>
      </Modal>

      {/* Model Card Modal */}
      <Modal open={!!showModelCard} onClose={() => setShowModelCard(null)} title="Model Card" size="lg">
        {modelCard && (
          <div className="space-y-6">
            <div className="grid grid-cols-2 gap-4">
              <div className="bg-gray-50 rounded-xl p-4">
                <p className="text-[10px] text-gray-400 uppercase font-semibold mb-1">Model</p>
                <p className="text-sm font-semibold text-gray-900">{modelCard.model_name}</p>
              </div>
              <div className="bg-gray-50 rounded-xl p-4">
                <p className="text-[10px] text-gray-400 uppercase font-semibold mb-1">Version</p>
                <p className="text-sm font-mono font-bold text-gray-900">v{modelCard.version}</p>
              </div>
            </div>
            {modelCard.description && <p className="text-sm text-gray-600">{modelCard.description}</p>}
            {modelCard.ethical_considerations && modelCard.ethical_considerations.length > 0 && (
              <div>
                <h4 className="text-sm font-semibold text-gray-700 mb-2">Ethical Considerations</h4>
                <ul className="space-y-1.5">
                  {modelCard.ethical_considerations.map((note, i) => (
                    <li key={i} className="text-sm text-gray-600 flex items-start gap-2">
                      <span className="w-1.5 h-1.5 rounded-full bg-gray-400 mt-1.5 shrink-0" />
                      {note}
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {modelCard.limitations && modelCard.limitations.length > 0 && (
              <div>
                <h4 className="text-sm font-semibold text-gray-700 mb-2">Limitations</h4>
                <ul className="space-y-1.5">
                  {modelCard.limitations.map((lim, i) => (
                    <li key={i} className="text-sm text-gray-600 flex items-start gap-2">
                      <span className="w-1.5 h-1.5 rounded-full bg-amber-400 mt-1.5 shrink-0" />
                      {lim}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}
      </Modal>
    </PageShell>
  )
}
