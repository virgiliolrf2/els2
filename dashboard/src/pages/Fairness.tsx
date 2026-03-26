import { useState } from 'react'
import {
  Scale, Plus, FileText, CheckCircle, XCircle,
  ShieldCheck, ShieldX, Hash, ClipboardList, BarChart3,
  Users, Fingerprint,
} from 'lucide-react'
import { motion } from 'framer-motion'
import PageShell from '@/components/layout/PageShell'
import Card from '@/components/ui/Card'
import Button from '@/components/ui/Button'
import Modal from '@/components/ui/Modal'
import { SkeletonCard, SkeletonList } from '@/components/ui/Skeleton'
import QueryErrorState from '@/components/ui/QueryErrorState'
import EmptyState from '@/components/ui/EmptyState'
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
  const { data: reports = [], isLoading, isError, error, refetch } = useFairnessReports()
  const { data: registryModels = [] } = useRegistryModels()
  const createReport = useCreateFairnessReport()
  const { showSuccess, showError } = useToast()

  const [showCreate, setShowCreate] = useState(false)
  const [selectedReportId, setSelectedReportId] = useState<number | null>(null)
  const [showModelCard, setShowModelCard] = useState<number | null>(null)
  const [selectedModel, setSelectedModel] = useState<number | null>(null)

  // Auto-select first report
  const activeReportId = selectedReportId ?? (reports.length > 0 ? reports[0].id : null)
  const activeReport = reports.find((r) => r.id === activeReportId) || null
  const { data: modelCard } = useModelCard(showModelCard ?? 0)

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

  // Count pass/fail criteria
  const criteria = d ? [
    d.passes_four_fifths_rule,
    d.passes_demographic_parity,
    d.passes_equalized_odds,
  ] : []
  const passCount = criteria.filter(Boolean).length
  const totalCriteria = criteria.length
  const overallPass = passCount === totalCriteria && totalCriteria > 0

  if (isError) {
    return (
      <PageShell title="Fairness & Bias" subtitle="Evaluate model fairness and generate model cards.">
        <QueryErrorState error={error} onRetry={refetch} />
      </PageShell>
    )
  }

  if (isLoading) {
    return (
      <PageShell title="Fairness & Bias" subtitle="Evaluate model fairness and generate model cards.">
        <SkeletonCard className="mb-6" />
        <SkeletonList rows={3} />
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
      {reports.length === 0 ? (
        <EmptyState
          icon={<Scale className="w-7 h-7" />}
          title="No fairness reports yet"
          description="Run a fairness evaluation on a model to check for bias and generate a model card."
          action={{ label: 'New Report', onClick: () => setShowCreate(true) }}
        />
      ) : (
        <>
          {/* Report Selector — Compliance Document Tabs */}
          <motion.div {...slideIn(0)} className="flex items-center gap-3 mb-6 overflow-x-auto pb-1">
            {reports.map((report) => {
              const isActive = activeReportId === report.id
              const passes = report.report_data?.passes_four_fifths_rule
              return (
                <button
                  key={report.id}
                  onClick={() => setSelectedReportId(report.id)}
                  className={`group flex items-center gap-3 px-5 py-3 rounded-xl text-sm font-medium transition-all whitespace-nowrap ${
                    isActive
                      ? 'bg-surface-2 shadow-md border border-white/10 text-white'
                      : 'bg-white/[0.03] border border-white/[0.06] text-gray-500 hover:bg-white/10 hover:text-gray-300'
                  }`}
                >
                  <div className={`w-7 h-7 rounded-lg flex items-center justify-center ${
                    passes
                      ? isActive ? 'bg-emerald-500/20' : 'bg-emerald-500/10'
                      : isActive ? 'bg-red-500/20' : 'bg-red-500/10'
                  }`}>
                    {passes ? (
                      <ShieldCheck className={`w-4 h-4 ${isActive ? 'text-emerald-600' : 'text-emerald-400'}`} />
                    ) : (
                      <ShieldX className={`w-4 h-4 ${isActive ? 'text-red-600' : 'text-red-400'}`} />
                    )}
                  </div>
                  <div className="text-left">
                    <p className="text-sm font-semibold">{report.model_name || `Model #${report.model_id}`}</p>
                    <p className={`text-[10px] font-bold uppercase tracking-wider ${passes ? 'text-emerald-500' : 'text-red-500'}`}>
                      {passes ? 'Compliant' : 'Non-Compliant'}
                    </p>
                  </div>
                </button>
              )
            })}
          </motion.div>

          {activeReport && d && (
            <div className="space-y-6">
              {/* §0 — Compliance Verdict Hero */}
              <motion.div {...slideIn(0.03)}>
                <div className="relative overflow-hidden rounded-2xl border border-white/10">
                  <div className={`absolute inset-0 ${
                    overallPass
                      ? 'bg-gradient-to-r from-emerald-900 via-emerald-800 to-teal-900'
                      : 'bg-gradient-to-r from-red-900 via-red-800 to-rose-900'
                  }`} />
                  <div className="absolute inset-0 bg-swarm opacity-15" />
                  {/* Ambient stamp glow */}
                  <div className={`absolute top-1/2 right-12 -translate-y-1/2 w-48 h-48 rounded-full blur-[80px] ${
                    overallPass ? 'bg-emerald-400/15' : 'bg-red-400/15'
                  }`} />

                  <div className="relative flex items-center justify-between p-6">
                    <div className="flex items-center gap-5">
                      {/* Verdict stamp */}
                      <div className={`w-16 h-16 rounded-2xl flex items-center justify-center shadow-lg ${
                        overallPass
                          ? 'bg-gradient-to-br from-emerald-400 to-emerald-600 shadow-emerald-500/30'
                          : 'bg-gradient-to-br from-red-400 to-red-600 shadow-red-500/30'
                      }`}>
                        {overallPass
                          ? <ShieldCheck className="w-8 h-8 text-white" />
                          : <ShieldX className="w-8 h-8 text-white" />
                        }
                      </div>
                      <div>
                        <p className="text-[10px] font-bold text-white/50 uppercase tracking-[0.15em] mb-1">Audit Verdict</p>
                        <h3 className="text-2xl font-display font-bold text-white">
                          {overallPass ? 'COMPLIANT' : 'NON-COMPLIANT'}
                        </h3>
                        <p className="text-sm text-white/50 mt-0.5">
                          {activeReport.model_name || `Model #${activeReport.model_id}`}
                        </p>
                      </div>
                    </div>

                    <div className="flex items-center gap-8">
                      {/* Score */}
                      <div className="text-right">
                        <p className="text-[10px] font-bold text-white/40 uppercase tracking-wider">Criteria Passed</p>
                        <p className={`text-3xl font-display font-bold ${overallPass ? 'text-emerald-400' : 'text-red-400'}`}>
                          {passCount}<span className="text-white/30 text-xl">/{totalCriteria}</span>
                        </p>
                      </div>
                      {/* Report ID */}
                      <div className="text-right hidden sm:block">
                        <p className="text-[10px] font-bold text-white/40 uppercase tracking-wider">Report ID</p>
                        <p className="text-sm font-mono text-white/60">#{String(activeReport.id).padStart(4, '0')}</p>
                      </div>
                    </div>
                  </div>
                </div>
              </motion.div>

              {/* §1 — Pass / Fail Scorecard */}
              <motion.div {...slideIn(0.06)}>
                <Card className="!p-0 overflow-hidden">
                  <div className="flex items-center gap-3 px-6 py-4 border-b border-white/[0.06] bg-white/[0.03]">
                    <div className="flex items-center justify-center w-6 h-6 rounded-md bg-gray-900 text-white text-[10px] font-bold font-mono">§1</div>
                    <h3 className="text-sm font-display font-semibold text-white">Compliance Criteria</h3>
                    <ClipboardList className="w-4 h-4 text-gray-400" />
                  </div>
                  <div className="p-6">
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
                  </div>
                </Card>
              </motion.div>

              {/* §2 — Bias Metrics with Zone Bars */}
              <motion.div {...slideIn(0.09)}>
                <Card className="!p-0 overflow-hidden">
                  <div className="flex items-center gap-3 px-6 py-4 border-b border-white/[0.06] bg-white/[0.03]">
                    <div className="flex items-center justify-center w-6 h-6 rounded-md bg-gray-900 text-white text-[10px] font-bold font-mono">§2</div>
                    <h3 className="text-sm font-display font-semibold text-white">Bias Metrics</h3>
                    <BarChart3 className="w-4 h-4 text-gray-400" />
                  </div>
                  <div className="p-6 space-y-4">
                    {Object.entries(METRIC_LABELS).map(([key, label]) => {
                      const val = d[key as keyof typeof d] as number | undefined
                      if (val == null) return null

                      const absVal = Math.abs(val)
                      const maxRange = key === 'disparate_impact' ? 1.5 : key === 'theil_index' ? 0.5 : 0.3
                      const pct = Math.min((absVal / maxRange) * 100, 100)
                      const isGood = key === 'disparate_impact'
                        ? val >= 0.8 && val <= 1.25
                        : absVal < 0.1
                      const isWarning = !isGood && (key === 'disparate_impact' ? val >= 0.6 : absVal < 0.2)
                      const barColor = isGood ? 'bg-emerald-500' : isWarning ? 'bg-amber-500' : 'bg-red-500'
                      const statusLabel = isGood ? 'PASS' : isWarning ? 'WARN' : 'FAIL'
                      const statusColor = isGood ? 'text-emerald-400 bg-emerald-500/10 border-emerald-500/20'
                        : isWarning ? 'text-amber-400 bg-amber-500/10 border-amber-500/20'
                        : 'text-red-400 bg-red-500/10 border-red-500/20'

                      return (
                        <div key={key} className="group">
                          <div className="flex items-center justify-between mb-1.5">
                            <span className="text-xs font-medium text-gray-300">{label}</span>
                            <div className="flex items-center gap-2">
                              <span className="text-xs font-mono text-gray-500">{val.toFixed(4)}</span>
                              <span className={`text-[10px] font-bold px-1.5 py-0.5 rounded border ${statusColor}`}>
                                {statusLabel}
                              </span>
                            </div>
                          </div>
                          {/* Zone bar with thresholds */}
                          <div className="relative h-3 bg-white/[0.06] rounded-full overflow-hidden">
                            <div
                              className={`h-full rounded-full transition-all duration-700 ${barColor}`}
                              style={{ width: `${pct}%` }}
                            />
                          </div>
                        </div>
                      )
                    })}
                  </div>
                </Card>
              </motion.div>

              {/* §3 — Group Comparison Table */}
              {d.group_accuracies && (
                <motion.div {...slideIn(0.12)}>
                  <Card className="!p-0 overflow-hidden">
                    <div className="flex items-center gap-3 px-6 py-4 border-b border-white/[0.06] bg-white/[0.03]">
                      <div className="flex items-center justify-center w-6 h-6 rounded-md bg-gray-900 text-white text-[10px] font-bold font-mono">§3</div>
                      <h3 className="text-sm font-display font-semibold text-white">Group Comparison</h3>
                      <Users className="w-4 h-4 text-gray-400" />
                    </div>
                    <div className="overflow-x-auto">
                      <table className="w-full text-sm">
                        <thead>
                          <tr className="border-b border-white/10 bg-white/[0.03]">
                            <th className="py-3 px-6 text-left text-[10px] font-bold text-gray-400 uppercase tracking-wider">Metric</th>
                            <th className="py-3 px-6 text-right">
                              <span className="text-[10px] font-bold uppercase tracking-wider text-blue-500">Unprotected</span>
                            </th>
                            <th className="py-3 px-6 text-right">
                              <span className="text-[10px] font-bold uppercase tracking-wider text-violet-500">Protected</span>
                            </th>
                            <th className="py-3 px-6 text-right text-[10px] font-bold text-gray-400 uppercase tracking-wider">Gap</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-white/[0.06]">
                          {[
                            { label: 'Accuracy', data: d.group_accuracies },
                            { label: 'Positive Rate', data: d.group_positive_rates },
                            { label: 'TPR (Recall)', data: d.group_true_positive_rates },
                            { label: 'FPR', data: d.group_false_positive_rates },
                          ].map(({ label, data }) => {
                            if (!data) return null
                            const gap = Math.abs(data.unprotected - data.protected)
                            const gapSeverity = gap < 0.05 ? 'text-emerald-400' : gap < 0.1 ? 'text-amber-400' : 'text-red-400'
                            return (
                              <tr key={label} className="hover:bg-white/[0.06]">
                                <td className="py-3 px-6 font-medium text-gray-300">{label}</td>
                                <td className="py-3 px-6 text-right font-mono text-blue-400">{(data.unprotected * 100).toFixed(1)}%</td>
                                <td className="py-3 px-6 text-right font-mono text-violet-400">{(data.protected * 100).toFixed(1)}%</td>
                                <td className={`py-3 px-6 text-right font-mono font-bold ${gapSeverity}`}>
                                  {(gap * 100).toFixed(1)}pp
                                </td>
                              </tr>
                            )
                          })}
                        </tbody>
                      </table>
                    </div>
                  </Card>
                </motion.div>
              )}

              {/* §4 — Feature Importance */}
              {Object.keys(activeReport.feature_importance || {}).length > 0 && (
                <motion.div {...slideIn(0.15)}>
                  <Card className="!p-0 overflow-hidden">
                    <div className="flex items-center gap-3 px-6 py-4 border-b border-white/[0.06] bg-white/[0.03]">
                      <div className="flex items-center justify-center w-6 h-6 rounded-md bg-gray-900 text-white text-[10px] font-bold font-mono">§4</div>
                      <h3 className="text-sm font-display font-semibold text-white">Feature Importance</h3>
                      <Fingerprint className="w-4 h-4 text-gray-400" />
                    </div>
                    <div className="p-6 space-y-3">
                      {Object.entries(activeReport.feature_importance)
                        .sort(([, a], [, b]) => b - a)
                        .map(([feat, score], idx) => (
                          <div key={feat} className="flex items-center gap-4">
                            <span className="text-[10px] font-mono text-gray-300 w-5">{String(idx + 1).padStart(2, '0')}</span>
                            <span className="text-sm text-gray-300 w-32 truncate font-medium">{feat}</span>
                            <div className="flex-1 h-2.5 bg-white/[0.06] rounded-full overflow-hidden">
                              <div
                                className="h-full bg-brand-gradient rounded-full transition-all duration-500"
                                style={{ width: `${Math.round(score * 100)}%` }}
                              />
                            </div>
                            <span className="text-xs font-mono text-gray-500 w-14 text-right">
                              {(score * 100).toFixed(1)}%
                            </span>
                          </div>
                        ))}
                    </div>
                  </Card>
                </motion.div>
              )}

              {/* Report Footer — Official Document Seal */}
              <motion.div {...slideIn(0.18)}>
                <div className="relative overflow-hidden rounded-xl border border-white/10">
                  <div className="absolute inset-0 bg-gradient-to-r from-white/[0.03] via-white/5 to-white/[0.03]" />
                  <div className="absolute right-6 top-1/2 -translate-y-1/2 w-20 h-20 rounded-full border-2 border-dashed border-white/10 flex items-center justify-center opacity-20">
                    <Scale className="w-8 h-8 text-gray-400" />
                  </div>
                  <div className="relative flex items-center justify-between px-5 py-4">
                    <div>
                      <div className="flex items-center gap-2 text-xs text-gray-500 mb-1">
                        <Hash className="w-3.5 h-3.5" />
                        <span className="font-mono font-bold">AUDIT-{String(activeReport.id).padStart(4, '0')}</span>
                        <span className="mx-1">&middot;</span>
                        <span>{activeReport.model_name || `Model #${activeReport.model_id}`}</span>
                      </div>
                      <div className="flex items-center gap-3 text-[10px] text-gray-400">
                        <span>Generated: {new Date().toLocaleDateString()}</span>
                        <span>&middot;</span>
                        <span className={`font-bold uppercase tracking-wider ${overallPass ? 'text-emerald-500' : 'text-red-500'}`}>
                          {overallPass ? 'Passed All Criteria' : 'Criteria Not Met'}
                        </span>
                      </div>
                    </div>
                    <Button
                      size="sm"
                      variant="secondary"
                      icon={<FileText className="w-3.5 h-3.5" />}
                      onClick={() => setShowModelCard(activeReport.id)}
                    >
                      View Model Card
                    </Button>
                  </div>
                </div>
              </motion.div>
            </div>
          )}
        </>
      )}

      {/* Create Modal */}
      <Modal open={showCreate} onClose={() => setShowCreate(false)} title="New Fairness Report" size="sm">
        <div className="space-y-5 pt-1">
          <div>
            <label className="block text-[13px] font-semibold text-gray-300 mb-2">Select Model</label>
            {registryModels.length === 0 ? (
              <p className="text-sm text-gray-400">No models in registry. Register a model first.</p>
            ) : (
              <div className="space-y-2 max-h-48 overflow-y-auto">
                {registryModels.map((model) => (
                  <button
                    key={model.id}
                    onClick={() => setSelectedModel(model.id)}
                    className={`w-full text-left px-4 py-3 rounded-xl border-2 transition-all ${
                      selectedModel === model.id
                        ? 'border-brand-500 bg-brand-500/10'
                        : 'border-white/10 hover:border-white/20'
                    }`}
                  >
                    <span className="text-sm font-medium text-white">{model.name}</span>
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
              <div className="bg-white/[0.03] rounded-xl p-4 border border-white/[0.06]">
                <p className="text-[10px] text-gray-400 uppercase font-bold tracking-wider mb-1">Model</p>
                <p className="text-sm font-display font-semibold text-white">{modelCard.model_name}</p>
              </div>
              <div className="bg-white/[0.03] rounded-xl p-4 border border-white/[0.06]">
                <p className="text-[10px] text-gray-400 uppercase font-bold tracking-wider mb-1">Version</p>
                <p className="text-sm font-mono font-bold text-white">v{modelCard.version}</p>
              </div>
            </div>
            {modelCard.description && <p className="text-sm text-gray-400 leading-relaxed">{modelCard.description}</p>}
            {modelCard.ethical_considerations && modelCard.ethical_considerations.length > 0 && (
              <div>
                <h4 className="text-sm font-display font-semibold text-gray-300 mb-2 flex items-center gap-2">
                  <Scale className="w-3.5 h-3.5 text-gray-400" />
                  Ethical Considerations
                </h4>
                <ul className="space-y-1.5">
                  {modelCard.ethical_considerations.map((note: string, i: number) => (
                    <li key={i} className="text-sm text-gray-400 flex items-start gap-2">
                      <span className="w-1.5 h-1.5 rounded-full bg-amber-400 mt-1.5 shrink-0" />
                      {note}
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {modelCard.limitations && modelCard.limitations.length > 0 && (
              <div>
                <h4 className="text-sm font-display font-semibold text-gray-300 mb-2 flex items-center gap-2">
                  <ShieldX className="w-3.5 h-3.5 text-gray-400" />
                  Limitations
                </h4>
                <ul className="space-y-1.5">
                  {modelCard.limitations.map((lim: string, i: number) => (
                    <li key={i} className="text-sm text-gray-400 flex items-start gap-2">
                      <span className="w-1.5 h-1.5 rounded-full bg-red-400 mt-1.5 shrink-0" />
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
