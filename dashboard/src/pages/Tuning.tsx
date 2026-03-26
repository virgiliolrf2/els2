import { useState } from 'react'
import {
  SlidersHorizontal, Plus, Trophy, Target, Zap,
  Clock, Hash, CheckCircle, XCircle, Loader2,
} from 'lucide-react'
import { motion } from 'framer-motion'
import {
  ScatterChart, Scatter, XAxis, YAxis, CartesianGrid, Tooltip,
  ResponsiveContainer, Cell,
} from 'recharts'
import PageShell from '@/components/layout/PageShell'
import Card from '@/components/ui/Card'
import Button from '@/components/ui/Button'
import Modal from '@/components/ui/Modal'
import Input from '@/components/ui/Input'
import Badge from '@/components/ui/Badge'
import { SkeletonCard, SkeletonStatsRow } from '@/components/ui/Skeleton'
import QueryErrorState from '@/components/ui/QueryErrorState'
import EmptyState from '@/components/ui/EmptyState'
import { useToast } from '@/hooks/useToast'
import { fadeScale } from '@/utils/animations'
import { useTuningJobs, useTuningJob, useCreateTuningJob } from '@/api/tuning'

const STRATEGY_LABELS: Record<string, string> = {
  bayesian: 'Bayesian',
  random: 'Random',
  grid: 'Grid',
}

const STRATEGY_ICONS: Record<string, string> = {
  bayesian: 'Gaussian Process optimization',
  random: 'Uniform random sampling',
  grid: 'Exhaustive grid search',
}

export default function Tuning() {
  const { data: jobs = [], isLoading, isError, error, refetch } = useTuningJobs()
  const createJob = useCreateTuningJob()
  const { showSuccess, showError } = useToast()

  const [showCreate, setShowCreate] = useState(false)
  const [selectedJobId, setSelectedJobId] = useState<number | null>(null)
  const [name, setName] = useState('')
  const [baseModel, setBaseModel] = useState('')
  const [dataset, setDataset] = useState('')
  const [strategy, setStrategy] = useState('bayesian')
  const [maxTrials, setMaxTrials] = useState('20')

  const activeJobId = selectedJobId ?? (jobs.length > 0 ? jobs[0].id : null)
  const { data: detailJob } = useTuningJob(activeJobId ?? 0)
  const detail = detailJob || jobs.find((j) => j.id === activeJobId) || null

  const handleCreate = () => {
    if (!name.trim() || !baseModel.trim()) return
    createJob.mutate(
      { name, base_model: baseModel, dataset, strategy, max_trials: parseInt(maxTrials) || 20 },
      {
        onSuccess: () => { setShowCreate(false); setName(''); setBaseModel(''); setDataset(''); showSuccess('Tuning job started') },
        onError: (err) => showError(err.message),
      },
    )
  }

  const scatterData = (detailJob?.trials ?? []).map((t) => ({
    trial: t.trial_number,
    loss: t.metrics?.loss != null ? Number(t.metrics.loss) : null,
    isBest: detail?.best_trial?.id === t.id,
    status: t.status,
  })).filter((d) => d.loss != null)

  const bestTrial = detail?.best_trial
  const totalTrials = detailJob?.trials?.length ?? 0
  const completedTrials = detailJob?.trials?.filter((t) => t.status === 'completed').length ?? 0
  const progressPct = totalTrials > 0 ? Math.round((completedTrials / totalTrials) * 100) : 0

  if (isError) {
    return (
      <PageShell title="Hyperparameter Tuning" subtitle="Automatically find the best hyperparameters for your models.">
        <QueryErrorState error={error} onRetry={refetch} />
      </PageShell>
    )
  }

  if (isLoading) {
    return (
      <PageShell title="Hyperparameter Tuning" subtitle="Automatically find the best hyperparameters for your models.">
        <SkeletonStatsRow count={2} className="mb-6" />
        <SkeletonCard />
      </PageShell>
    )
  }

  return (
    <PageShell
      title="Hyperparameter Tuning"
      subtitle="Automatically find the best hyperparameters for your models."
      action={
        <Button icon={<Plus className="w-4 h-4" />} onClick={() => setShowCreate(true)}>
          New Tuning Job
        </Button>
      }
    >
      {jobs.length === 0 ? (
        <EmptyState
          icon={<SlidersHorizontal className="w-7 h-7" />}
          title="No tuning jobs yet"
          description="Create a tuning job to automatically search for optimal hyperparameters."
          action={{ label: 'New Tuning Job', onClick: () => setShowCreate(true) }}
        />
      ) : (
        <>
          {/* Job tabs */}
          <motion.div {...fadeScale(0)} className="flex items-center gap-2 mb-6 overflow-x-auto pb-1">
            {jobs.map((job) => (
              <button
                key={job.id}
                onClick={() => setSelectedJobId(job.id)}
                className={`px-4 py-2 rounded-xl text-sm font-medium transition-all whitespace-nowrap ${
                  (activeJobId === job.id)
                    ? 'bg-gradient-to-r from-amber-500 to-orange-500 text-white shadow-lg shadow-amber-500/20'
                    : 'bg-white/[0.06] text-gray-400 hover:bg-white/10 border border-transparent'
                }`}
              >
                {job.name}
                <span className="ml-2 text-xs opacity-70">
                  {job.status === 'running' ? '...' : job.status === 'completed' ? '\u2713' : '\u2717'}
                </span>
              </button>
            ))}
          </motion.div>

          {detail && (
            <div className="space-y-6">
              {/* Compact Best Trial + Progress Strip */}
              {bestTrial && (
                <motion.div {...fadeScale(0.03)}>
                  <div className="flex items-stretch gap-4">
                    {/* Best Trial Card */}
                    <div className="flex-1 relative overflow-hidden rounded-2xl border border-amber-500/20 bg-gradient-to-r from-amber-500/10 via-amber-500/5 to-amber-500/10">
                      <div className="absolute top-0 right-0 w-32 h-32 bg-amber-300/10 rounded-full blur-[50px]" />
                      <div className="relative p-5 flex items-center gap-4">
                        <div className="w-12 h-12 rounded-xl bg-gradient-to-br from-amber-400 to-amber-600 flex items-center justify-center shadow-lg shadow-amber-500/20">
                          <Trophy className="w-6 h-6 text-white" />
                        </div>
                        <div className="flex-1 min-w-0">
                          <div className="flex items-center gap-2 mb-1">
                            <span className="text-sm font-display font-bold text-amber-200">Best Trial #{bestTrial.trial_number}</span>
                            <Badge variant="warning">winner</Badge>
                          </div>
                          <div className="flex items-center gap-4 flex-wrap">
                            <span className="text-sm text-amber-300">
                              Loss: <span className="font-mono font-bold">{bestTrial.metrics?.loss != null ? Number(bestTrial.metrics.loss).toFixed(4) : '--'}</span>
                            </span>
                            {Object.entries(bestTrial.params || {}).slice(0, 3).map(([k, v]) => (
                              <span key={k} className="text-xs text-amber-400 bg-amber-500/15 px-2 py-0.5 rounded-lg">
                                {k}: <span className="font-mono font-semibold">{String(v)}</span>
                              </span>
                            ))}
                          </div>
                        </div>
                      </div>
                    </div>

                    {/* Progress Ring Card */}
                    <div className="w-40 shrink-0 rounded-2xl border border-white/10 bg-surface-2 flex flex-col items-center justify-center p-4">
                      <div className="relative w-20 h-20">
                        <svg className="w-20 h-20 -rotate-90" viewBox="0 0 80 80">
                          <circle cx="40" cy="40" r="34" fill="none" stroke="#f3f4f6" strokeWidth="6" />
                          <motion.circle
                            cx="40" cy="40" r="34" fill="none"
                            stroke="url(#amber-gradient)"
                            strokeWidth="6" strokeLinecap="round"
                            strokeDasharray={`${2 * Math.PI * 34}`}
                            initial={{ strokeDashoffset: 2 * Math.PI * 34 }}
                            animate={{ strokeDashoffset: 2 * Math.PI * 34 * (1 - progressPct / 100) }}
                            transition={{ duration: 1, ease: 'easeOut' }}
                          />
                          <defs>
                            <linearGradient id="amber-gradient" x1="0%" y1="0%" x2="100%" y2="0%">
                              <stop offset="0%" stopColor="#f59e0b" />
                              <stop offset="100%" stopColor="#ea580c" />
                            </linearGradient>
                          </defs>
                        </svg>
                        <div className="absolute inset-0 flex items-center justify-center">
                          <span className="text-lg font-display font-bold text-white">{progressPct}%</span>
                        </div>
                      </div>
                      <p className="text-[10px] font-bold text-gray-400 uppercase tracking-wider mt-2">
                        {completedTrials}/{totalTrials} trials
                      </p>
                    </div>
                  </div>
                </motion.div>
              )}

              {/* Two-Column: Chart + Trial Cards */}
              <div className="flex flex-col lg:flex-row gap-6">
                {/* Left — Scatter Chart */}
                {scatterData.length > 0 && (
                  <motion.div {...fadeScale(0.06)} className="flex-1">
                    <Card className="!p-0 overflow-hidden h-full">
                      <div className="px-6 pt-5 pb-2 flex items-center justify-between">
                        <div className="flex items-center gap-2">
                          <Target className="w-4 h-4 text-gray-400" />
                          <h3 className="text-sm font-display font-semibold text-white">Search Space</h3>
                        </div>
                        <div className="flex items-center gap-4 text-xs text-gray-500">
                          <span className="flex items-center gap-1.5">
                            <span className="w-3 h-3 rounded-full bg-gradient-to-r from-amber-400 to-amber-500" /> Best
                          </span>
                          <span className="flex items-center gap-1.5">
                            <span className="w-2.5 h-2.5 rounded-full bg-brand-500" /> Trials
                          </span>
                        </div>
                      </div>
                      <ResponsiveContainer width="100%" height={380}>
                        <ScatterChart margin={{ top: 10, right: 30, bottom: 25, left: 20 }}>
                          <CartesianGrid strokeDasharray="3 3" stroke="#f3f4f6" />
                          <XAxis
                            dataKey="trial" name="Trial"
                            tick={{ fontSize: 11, fill: '#9ca3af' }}
                            axisLine={{ stroke: '#e5e7eb' }}
                            tickLine={false}
                            label={{ value: 'Trial', position: 'bottom', offset: 0, fontSize: 11, fill: '#9ca3af' }}
                          />
                          <YAxis
                            dataKey="loss" name="Loss"
                            tick={{ fontSize: 11, fill: '#9ca3af' }}
                            axisLine={{ stroke: '#e5e7eb' }}
                            tickLine={false} width={50}
                            label={{ value: 'Loss', angle: -90, position: 'insideLeft', offset: 10, fontSize: 11, fill: '#9ca3af' }}
                          />
                          <Tooltip
                            contentStyle={{
                              backgroundColor: 'white', border: '1px solid #e5e7eb',
                              borderRadius: '12px', fontSize: '12px', boxShadow: '0 4px 12px rgba(0,0,0,0.05)',
                            }}
                            formatter={(value: number) => [value.toFixed(4), 'Loss']}
                          />
                          <Scatter data={scatterData}>
                            {scatterData.map((entry, i) => (
                              <Cell key={i} fill={entry.isBest ? '#f59e0b' : '#10b981'} r={entry.isBest ? 9 : 5} />
                            ))}
                          </Scatter>
                        </ScatterChart>
                      </ResponsiveContainer>
                    </Card>
                  </motion.div>
                )}

                {/* Right — Scrollable Trial Cards */}
                {detailJob?.trials && detailJob.trials.length > 0 && (
                  <motion.div {...fadeScale(0.09)} className="lg:w-80 shrink-0">
                    <div className="flex items-center gap-2 mb-3">
                      <Zap className="w-4 h-4 text-gray-400" />
                      <h3 className="text-sm font-display font-semibold text-white">All Trials</h3>
                      <span className="text-xs text-gray-400 ml-auto font-mono">{detailJob.trials.length}</span>
                    </div>
                    <div className="space-y-2.5 max-h-[420px] overflow-y-auto pr-1 scrollbar-thin">
                      {detailJob.trials.map((trial) => {
                        const isBest = bestTrial?.id === trial.id
                        const isCompleted = trial.status === 'completed'
                        const isFailed = trial.status === 'cancelled' || trial.status === 'failed'
                        return (
                          <Card
                            key={trial.id}
                            padding="sm"
                            className={`!p-3.5 relative overflow-hidden ${isBest ? '!border-amber-300 !shadow-amber-100' : ''}`}
                          >
                            {isBest && <div className="absolute top-0 left-0 right-0 h-[2px] bg-gradient-to-r from-amber-400 to-orange-400" />}
                            <div className="flex items-center justify-between mb-2">
                              <div className="flex items-center gap-2">
                                <span className="text-xs font-mono font-bold text-gray-500">#{trial.trial_number}</span>
                                {isBest && <Trophy className="w-3.5 h-3.5 text-amber-500" />}
                              </div>
                              <span className={`inline-flex items-center gap-1 text-[10px] font-semibold px-2 py-0.5 rounded-full ${
                                isCompleted ? 'bg-emerald-500/10 text-emerald-400' :
                                isFailed ? 'bg-red-500/10 text-red-400' :
                                'bg-blue-500/10 text-blue-400'
                              }`}>
                                {isCompleted ? <CheckCircle className="w-3 h-3" /> :
                                 isFailed ? <XCircle className="w-3 h-3" /> :
                                 <Loader2 className="w-3 h-3 animate-spin" />}
                                {trial.status}
                              </span>
                            </div>
                            <div className="flex items-baseline justify-between mb-2">
                              <span className="text-xs text-gray-500">Loss</span>
                              <span className={`font-mono text-sm font-bold ${isBest ? 'text-amber-400' : 'text-white'}`}>
                                {trial.metrics?.loss != null ? Number(trial.metrics.loss).toFixed(4) : '--'}
                              </span>
                            </div>
                            {trial.duration && (
                              <div className="flex items-baseline justify-between mb-2">
                                <span className="text-xs text-gray-500">Duration</span>
                                <span className="font-mono text-xs text-gray-400">{Number(trial.duration).toFixed(1)}s</span>
                              </div>
                            )}
                            {Object.keys(trial.params || {}).length > 0 && (
                              <div className="flex flex-wrap gap-1 mt-1">
                                {Object.entries(trial.params || {}).map(([k, v]) => (
                                  <span key={k} className="text-[10px] font-mono bg-white/[0.06] text-gray-400 px-1.5 py-0.5 rounded">
                                    {k}={String(v)}
                                  </span>
                                ))}
                              </div>
                            )}
                          </Card>
                        )
                      })}
                    </div>
                  </motion.div>
                )}
              </div>
            </div>
          )}
        </>
      )}

      {/* Create Modal */}
      <Modal open={showCreate} onClose={() => setShowCreate(false)} title="New Tuning Job" size="sm">
        <div className="space-y-5 pt-1">
          <Input label="Name" value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. llama-lr-search" />
          <Input label="Base Model" value={baseModel} onChange={(e) => setBaseModel(e.target.value)} placeholder="e.g. meta-llama/Llama-3.2-1B" />
          <Input label="Dataset" value={dataset} onChange={(e) => setDataset(e.target.value)} placeholder="Dataset name or path" />
          <div>
            <label className="block text-[13px] font-semibold text-gray-300 mb-2">Strategy</label>
            <div className="grid grid-cols-3 gap-2">
              {(['bayesian', 'random', 'grid'] as const).map((s) => (
                <button
                  key={s}
                  onClick={() => setStrategy(s)}
                  className={`py-3 rounded-xl border-2 text-sm font-semibold transition-all ${
                    strategy === s ? 'border-amber-500 bg-gradient-to-r from-amber-500 to-orange-500 text-white shadow-lg shadow-amber-500/20' : 'border-white/10 text-gray-400 hover:border-white/20'
                  }`}
                >
                  {STRATEGY_LABELS[s]}
                  <p className={`text-[10px] font-normal mt-0.5 ${strategy === s ? 'text-white/70' : 'text-gray-400'}`}>
                    {STRATEGY_ICONS[s]}
                  </p>
                </button>
              ))}
            </div>
          </div>
          <Input label="Max Trials" type="number" value={maxTrials} onChange={(e) => setMaxTrials(e.target.value)} />
          <Button onClick={handleCreate} className="w-full" loading={createJob.isPending} icon={<SlidersHorizontal className="w-4 h-4" />}>
            Start Tuning
          </Button>
        </div>
      </Modal>
    </PageShell>
  )
}
