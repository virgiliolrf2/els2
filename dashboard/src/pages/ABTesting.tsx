import { useState } from 'react'
import {
  GitMerge, Plus, Trophy, AlertTriangle, Square,
  ArrowUp, ArrowDown, Swords, Crown,
} from 'lucide-react'
import { motion } from 'framer-motion'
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
import { slideIn } from '@/utils/animations'
import {
  useABTests, useABTest, useCreateABTest,
  useUpdateABTest, usePromoteABWinner, type ABTest,
} from '@/api/ab_testing'
import { useRegistryModels } from '@/api/registry'

export default function ABTesting() {
  const { data: tests = [], isLoading, isError, error, refetch } = useABTests()
  const { data: registryModels = [] } = useRegistryModels()
  const createTest = useCreateABTest()
  const updateTest = useUpdateABTest()
  const promoteWinner = usePromoteABWinner()
  const { showSuccess, showError } = useToast()

  const [showCreate, setShowCreate] = useState(false)
  const [selectedTestId, setSelectedTestId] = useState<number | null>(null)
  const [showConfirmStop, setShowConfirmStop] = useState<ABTest | null>(null)
  const [showConfirmPromote, setShowConfirmPromote] = useState<{ test: ABTest; winner: string } | null>(null)
  const [name, setName] = useState('')
  const [modelAId, setModelAId] = useState<number | null>(null)
  const [modelBId, setModelBId] = useState<number | null>(null)
  const [trafficSplit, setTrafficSplit] = useState(50)

  const activeTestId = selectedTestId ?? (tests.length > 0 ? tests[0].id : null)
  const { data: detailTest } = useABTest(activeTestId ?? 0)
  const detail = detailTest || tests.find((t) => t.id === activeTestId) || null

  const handleCreate = () => {
    if (!name.trim() || !modelAId || !modelBId) return
    createTest.mutate(
      { name, model_a_id: modelAId, model_b_id: modelBId, traffic_split: trafficSplit / 100 },
      {
        onSuccess: () => { setShowCreate(false); setName(''); setModelAId(null); setModelBId(null); setTrafficSplit(50); showSuccess('A/B test created') },
        onError: (err) => showError(err.message),
      },
    )
  }

  const handleStop = (test: ABTest) => {
    updateTest.mutate({ id: test.id, status: 'stopped' }, {
      onSuccess: () => { setShowConfirmStop(null); showSuccess('Test stopped') },
      onError: (err) => showError(err.message),
    })
  }

  const handlePromote = (testId: number, winner: string) => {
    promoteWinner.mutate({ id: testId, winner }, {
      onSuccess: () => { setShowConfirmPromote(null); showSuccess(`Variant ${winner.toUpperCase()} promoted`) },
      onError: (err) => showError(err.message),
    })
  }

  const metricsA = detail?.metrics?.a
  const metricsB = detail?.metrics?.b
  const aSuccessRate = metricsA?.success_rate ?? 0
  const bSuccessRate = metricsB?.success_rate ?? 0
  const aLatency = metricsA?.avg_latency ?? Infinity
  const bLatency = metricsB?.avg_latency ?? Infinity
  const suggestedWinner = bSuccessRate > aSuccessRate && bLatency <= aLatency ? 'b' : aSuccessRate > bSuccessRate ? 'a' : null

  if (isError) {
    return (
      <PageShell title="A/B Testing" subtitle="Compare model variants with live traffic splitting.">
        <QueryErrorState error={error} onRetry={refetch} />
      </PageShell>
    )
  }

  if (isLoading) {
    return (
      <PageShell title="A/B Testing" subtitle="Compare model variants with live traffic splitting.">
        <SkeletonCard className="mb-6" />
        <SkeletonStatsRow count={2} />
      </PageShell>
    )
  }

  return (
    <PageShell
      title="A/B Testing"
      subtitle="Compare model variants with live traffic splitting."
      action={
        <Button icon={<Plus className="w-4 h-4" />} onClick={() => setShowCreate(true)}>
          New A/B Test
        </Button>
      }
    >
      {tests.length === 0 ? (
        <EmptyState
          icon={<GitMerge className="w-7 h-7" />}
          title="No A/B tests yet"
          description="Create an A/B test to compare two model variants with live traffic."
          action={{ label: 'New A/B Test', onClick: () => setShowCreate(true) }}
        />
      ) : (
        <>
          {/* Test Selector — Arena Match Cards */}
          <motion.div {...slideIn(0)} className="flex items-center gap-3 mb-6 overflow-x-auto pb-1">
            {tests.map((test) => {
              const isActive = activeTestId === test.id
              const hasWinner = !!test.winner
              const isRunning = test.status === 'running'
              return (
                <button
                  key={test.id}
                  onClick={() => setSelectedTestId(test.id)}
                  className={`relative px-5 py-3 rounded-xl text-sm font-medium transition-all whitespace-nowrap border-2 ${
                    isActive
                      ? hasWinner
                        ? 'border-emerald-400 bg-emerald-500/10 text-emerald-300 shadow-sm'
                        : 'border-blue-400 bg-gradient-to-r from-blue-500/10 to-violet-500/10 text-blue-300 shadow-sm'
                      : 'border-white/10 bg-surface-2 text-gray-400 hover:border-white/20 hover:shadow-sm'
                  }`}
                >
                  <div className="flex items-center gap-2">
                    {isRunning && !hasWinner && (
                      <span className="relative flex h-2 w-2">
                        <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-blue-400 opacity-75" />
                        <span className="relative inline-flex rounded-full h-2 w-2 bg-blue-500" />
                      </span>
                    )}
                    <Swords className={`w-3.5 h-3.5 ${isActive ? hasWinner ? 'text-emerald-500' : 'text-blue-500' : 'text-gray-400'}`} />
                    {test.name}
                    {hasWinner && <Crown className="w-3.5 h-3.5 text-amber-500" />}
                  </div>
                </button>
              )
            })}
          </motion.div>

          {detail && (
            <div className="space-y-6">
              {/* Versus Arena — Hero section */}
              <motion.div {...slideIn(0.05)}>
                <div className="relative overflow-hidden rounded-2xl">
                  {/* Dark arena background */}
                  <div className="absolute inset-0 bg-gradient-to-r from-blue-950 via-gray-900 to-violet-950" />
                  <div className="absolute inset-0 bg-swarm opacity-10" />
                  <div className="absolute left-0 top-0 w-1/2 h-full bg-blue-500/5" />
                  <div className="absolute right-0 top-0 w-1/2 h-full bg-violet-500/5" />

                  <div className="relative grid grid-cols-[1fr,auto,1fr] gap-4 p-8">
                    {/* Variant A */}
                    <div className={`rounded-xl p-5 border ${detail.winner === 'a' ? 'border-emerald-500/50 bg-emerald-500/10' : 'border-blue-500/20 bg-blue-500/5'}`}>
                      <div className="flex items-center justify-between mb-4">
                        <div>
                          <p className="text-[10px] font-bold text-blue-400 uppercase tracking-wider">Variant A</p>
                          <p className="text-sm font-display font-bold text-white mt-0.5">{detail.model_a_name || `Model #${detail.model_a_id}`}</p>
                          <span className="text-[10px] text-blue-300/60 uppercase">Control</span>
                        </div>
                        {detail.winner === 'a' && <Crown className="w-6 h-6 text-emerald-400" />}
                      </div>
                      <div className="space-y-2.5 text-sm">
                        <div className="flex justify-between"><span className="text-gray-400">Requests</span><span className="font-mono font-medium text-white">{(metricsA?.total_requests ?? 0).toLocaleString()}</span></div>
                        <div className="flex justify-between"><span className="text-gray-400">Success</span><span className="font-mono font-medium text-white">{((metricsA?.success_rate ?? 0) * 100).toFixed(1)}%{aSuccessRate > bSuccessRate && <span className="ml-1 text-emerald-400 text-xs">best</span>}</span></div>
                        <div className="flex justify-between"><span className="text-gray-400">Latency</span><span className="font-mono font-medium text-white">{(metricsA?.avg_latency ?? 0).toFixed(0)}ms{aLatency < bLatency && <span className="ml-1 text-emerald-400 text-xs">best</span>}</span></div>
                        <div className="flex justify-between"><span className="text-gray-400">Errors</span><span className="font-mono font-medium text-white">{((metricsA?.error_rate ?? 0) * 100).toFixed(1)}%</span></div>
                      </div>
                      {detail.status === 'running' && (
                        <div className="mt-4">
                          <Button size="sm" onClick={() => setShowConfirmPromote({ test: detail, winner: 'a' })} icon={<Trophy className="w-3.5 h-3.5" />}>
                            Promote A
                          </Button>
                        </div>
                      )}
                    </div>

                    {/* VS Badge */}
                    <div className="flex items-center justify-center">
                      <div className="relative">
                        <div className="w-16 h-16 rounded-full bg-gradient-to-br from-blue-600 to-violet-600 flex items-center justify-center shadow-lg">
                          <Swords className="w-7 h-7 text-white" />
                        </div>
                        <div className="absolute -bottom-5 left-1/2 -translate-x-1/2">
                          <span className="text-[10px] font-bold text-gray-500 uppercase tracking-widest">VS</span>
                        </div>
                      </div>
                    </div>

                    {/* Variant B */}
                    <div className={`rounded-xl p-5 border ${detail.winner === 'b' ? 'border-emerald-500/50 bg-emerald-500/10' : 'border-violet-500/20 bg-violet-500/5'}`}>
                      <div className="flex items-center justify-between mb-4">
                        <div>
                          <p className="text-[10px] font-bold text-violet-400 uppercase tracking-wider">Variant B</p>
                          <p className="text-sm font-display font-bold text-white mt-0.5">{detail.model_b_name || `Model #${detail.model_b_id}`}</p>
                          <span className="text-[10px] text-violet-300/60 uppercase">Challenger</span>
                        </div>
                        {detail.winner === 'b' && <Crown className="w-6 h-6 text-emerald-400" />}
                        {suggestedWinner === 'b' && !detail.winner && <Badge variant="success" className="!text-[9px]">LEADING</Badge>}
                      </div>
                      <div className="space-y-2.5 text-sm">
                        <div className="flex justify-between"><span className="text-gray-400">Requests</span><span className="font-mono font-medium text-white">{(metricsB?.total_requests ?? 0).toLocaleString()}</span></div>
                        <div className="flex justify-between"><span className="text-gray-400">Success</span><span className="font-mono font-medium text-white">{((metricsB?.success_rate ?? 0) * 100).toFixed(1)}%{bSuccessRate > aSuccessRate && <span className="ml-1 text-emerald-400 text-xs">best</span>}</span></div>
                        <div className="flex justify-between"><span className="text-gray-400">Latency</span><span className="font-mono font-medium text-white">{(metricsB?.avg_latency ?? 0).toFixed(0)}ms{bLatency < aLatency && <span className="ml-1 text-emerald-400 text-xs">best</span>}</span></div>
                        <div className="flex justify-between"><span className="text-gray-400">Errors</span><span className="font-mono font-medium text-white">{((metricsB?.error_rate ?? 0) * 100).toFixed(1)}%</span></div>
                      </div>
                      {detail.status === 'running' && (
                        <div className="mt-4">
                          <Button size="sm" variant="secondary" onClick={() => setShowConfirmPromote({ test: detail, winner: 'b' })} icon={<Trophy className="w-3.5 h-3.5" />}>
                            Promote B
                          </Button>
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              </motion.div>

              {/* Traffic Split Bar — Animated */}
              <motion.div {...slideIn(0.1)}>
                <Card className="!p-5">
                  <h3 className="text-sm font-display font-semibold text-gray-300 mb-3">Traffic Split</h3>
                  <div className="flex h-5 rounded-full overflow-hidden shadow-inner bg-white/[0.06]">
                    <motion.div
                      initial={{ width: 0 }}
                      animate={{ width: `${Math.round((1 - (detail.traffic_split || 0.5)) * 100)}%` }}
                      transition={{ duration: 0.8, ease: 'easeOut' }}
                      className="bg-gradient-to-r from-blue-500 to-blue-400 flex items-center justify-end pr-2"
                    >
                      <span className="text-[10px] font-bold text-white/90">{Math.round((1 - (detail.traffic_split || 0.5)) * 100)}%</span>
                    </motion.div>
                    <motion.div
                      initial={{ width: 0 }}
                      animate={{ width: `${Math.round((detail.traffic_split || 0.5) * 100)}%` }}
                      transition={{ duration: 0.8, ease: 'easeOut' }}
                      className="bg-gradient-to-r from-violet-500 to-violet-400 flex items-center pl-2"
                    >
                      <span className="text-[10px] font-bold text-white/90">{Math.round((detail.traffic_split || 0.5) * 100)}%</span>
                    </motion.div>
                  </div>
                  <div className="flex justify-between mt-2 text-xs text-gray-500">
                    <span className="flex items-center gap-1.5"><span className="w-2.5 h-2.5 rounded-full bg-blue-500" /> Variant A</span>
                    <span className="flex items-center gap-1.5"><span className="w-2.5 h-2.5 rounded-full bg-violet-500" /> Variant B</span>
                  </div>
                </Card>
              </motion.div>

              {/* Metrics Delta Table */}
              {metricsA && metricsB && (
                <motion.div {...slideIn(0.15)}>
                  <Card className="!p-0 overflow-hidden">
                    <div className="px-5 pt-4 pb-3">
                      <h3 className="text-sm font-display font-semibold text-gray-300">Metrics Comparison</h3>
                    </div>
                    <div className="overflow-x-auto">
                      <table className="w-full text-sm">
                        <thead>
                          <tr className="border-y border-white/10 bg-white/[0.03]">
                            <th className="py-2.5 px-4 text-left text-[10px] font-bold text-gray-400 uppercase tracking-wider">Metric</th>
                            <th className="py-2.5 px-4 text-right text-[10px] font-bold text-blue-400 uppercase tracking-wider">A</th>
                            <th className="py-2.5 px-4 text-right text-[10px] font-bold text-violet-400 uppercase tracking-wider">B</th>
                            <th className="py-2.5 px-4 text-right text-[10px] font-bold text-gray-400 uppercase tracking-wider">Delta</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-white/[0.06]">
                          {[
                            { label: 'Success Rate', a: aSuccessRate * 100, b: bSuccessRate * 100, fmt: (v: number) => `${v.toFixed(1)}%`, higher: true },
                            { label: 'Avg Latency', a: metricsA.avg_latency, b: metricsB.avg_latency, fmt: (v: number) => `${v.toFixed(0)}ms`, higher: false },
                            { label: 'Error Rate', a: (metricsA.error_rate ?? 0) * 100, b: (metricsB.error_rate ?? 0) * 100, fmt: (v: number) => `${v.toFixed(1)}%`, higher: false },
                            { label: 'Total Tokens', a: metricsA.total_tokens, b: metricsB.total_tokens, fmt: (v: number) => v.toLocaleString(), higher: true },
                          ].map((row) => {
                            const delta = row.b - row.a
                            const isBetter = row.higher ? delta > 0 : delta < 0
                            return (
                              <tr key={row.label} className="hover:bg-white/[0.06]">
                                <td className="py-2.5 px-4 font-medium text-gray-300">{row.label}</td>
                                <td className="py-2.5 px-4 text-right font-mono">{row.fmt(row.a)}</td>
                                <td className="py-2.5 px-4 text-right font-mono">{row.fmt(row.b)}</td>
                                <td className={`py-2.5 px-4 text-right font-mono flex items-center justify-end gap-1 ${
                                  delta === 0 ? 'text-gray-400' : isBetter ? 'text-emerald-400' : 'text-red-400'
                                }`}>
                                  {delta !== 0 && (isBetter ? <ArrowUp className="w-3 h-3" /> : <ArrowDown className="w-3 h-3" />)}
                                  {delta > 0 ? '+' : ''}{row.fmt(delta)}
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

              {/* Recommendation / Significance Card */}
              {metricsA && metricsB && (metricsA.total_requests ?? 0) + (metricsB.total_requests ?? 0) > 0 && (
                <motion.div {...slideIn(0.2)}>
                  <div className={`flex items-center gap-4 px-5 py-3.5 rounded-xl border ${
                    suggestedWinner
                      ? 'bg-emerald-500/10 border-emerald-500/20'
                      : 'bg-white/[0.03] border-white/10'
                  }`}>
                    {suggestedWinner ? (
                      <>
                        <div className="w-8 h-8 rounded-lg bg-emerald-500/20 flex items-center justify-center">
                          <Trophy className="w-4 h-4 text-emerald-400" />
                        </div>
                        <div className="flex-1">
                          <p className="text-sm font-semibold text-emerald-300">
                            Variant {suggestedWinner.toUpperCase()} is leading
                          </p>
                          <p className="text-xs text-emerald-400/70">
                            Higher success rate{suggestedWinner === 'b' && bLatency <= aLatency ? ' and lower latency' : ''}
                          </p>
                        </div>
                      </>
                    ) : (
                      <>
                        <div className="w-8 h-8 rounded-lg bg-white/[0.06] flex items-center justify-center">
                          <GitMerge className="w-4 h-4 text-gray-500" />
                        </div>
                        <div className="flex-1">
                          <p className="text-sm font-semibold text-gray-300">No clear winner yet</p>
                          <p className="text-xs text-gray-500">Continue collecting data for a decisive result</p>
                        </div>
                      </>
                    )}
                  </div>
                </motion.div>
              )}

              {/* Stop button */}
              {detail.status === 'running' && (
                <motion.div {...slideIn(0.25)}>
                  <Button variant="danger" size="sm" icon={<Square className="w-3.5 h-3.5" />} onClick={() => setShowConfirmStop(detail)}>
                    Stop Test
                  </Button>
                </motion.div>
              )}
            </div>
          )}
        </>
      )}

      {/* Create Modal */}
      <Modal open={showCreate} onClose={() => setShowCreate(false)} title="New A/B Test" size="md">
        <div className="space-y-5 pt-1">
          <Input label="Test Name" value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. llama-v1-vs-v2" />
          <div>
            <label className="block text-[13px] font-semibold text-gray-300 mb-2">Model A (Control)</label>
            {registryModels.length === 0 ? (
              <p className="text-sm text-gray-400">No models in registry.</p>
            ) : (
              <div className="space-y-2 max-h-36 overflow-y-auto">
                {registryModels.filter((m) => m.stage === 'production' || m.stage === 'staging').map((model) => (
                  <button key={model.id} onClick={() => setModelAId(model.id)} className={`w-full text-left px-4 py-3 rounded-xl border-2 transition-all ${modelAId === model.id ? 'border-blue-500 bg-blue-500/10' : 'border-white/10 hover:border-white/20'}`}>
                    <span className="text-sm font-medium text-white">{model.name}</span>
                    <span className="text-xs text-gray-400 ml-2">v{model.version} &middot; {model.stage}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
          <div>
            <label className="block text-[13px] font-semibold text-gray-300 mb-2">Model B (Challenger)</label>
            <div className="space-y-2 max-h-36 overflow-y-auto">
              {registryModels.filter((m) => m.id !== modelAId && (m.stage === 'production' || m.stage === 'staging')).map((model) => (
                <button key={model.id} onClick={() => setModelBId(model.id)} className={`w-full text-left px-4 py-3 rounded-xl border-2 transition-all ${modelBId === model.id ? 'border-violet-500 bg-violet-500/10' : 'border-white/10 hover:border-white/20'}`}>
                  <span className="text-sm font-medium text-white">{model.name}</span>
                  <span className="text-xs text-gray-400 ml-2">v{model.version} &middot; {model.stage}</span>
                </button>
              ))}
            </div>
          </div>
          <div>
            <label className="block text-[13px] font-semibold text-gray-300 mb-2">Traffic to Variant B: {trafficSplit}%</label>
            <input type="range" min="5" max="95" step="5" value={trafficSplit} onChange={(e) => setTrafficSplit(Number(e.target.value))} className="w-full accent-brand-500" />
            <div className="flex justify-between text-xs text-gray-400 mt-1"><span>A: {100 - trafficSplit}%</span><span>B: {trafficSplit}%</span></div>
          </div>
          <Button onClick={handleCreate} className="w-full" loading={createTest.isPending} disabled={!name.trim() || !modelAId || !modelBId} icon={<GitMerge className="w-4 h-4" />}>
            Create Test
          </Button>
        </div>
      </Modal>

      {/* Confirm Stop */}
      <Modal open={!!showConfirmStop} onClose={() => setShowConfirmStop(null)} title="Stop A/B Test" size="sm">
        <div className="space-y-6 pt-1">
          <div className="flex items-start gap-3.5 p-4 bg-red-500/10 rounded-xl border border-red-500/20">
            <AlertTriangle className="w-5 h-5 text-red-400 shrink-0 mt-0.5" />
            <p className="text-[14px] text-red-300">This will stop the test and freeze all metrics.</p>
          </div>
          <div className="flex gap-3">
            <Button variant="ghost" className="flex-1" onClick={() => setShowConfirmStop(null)}>Cancel</Button>
            <Button variant="danger" className="flex-1" loading={updateTest.isPending} onClick={() => showConfirmStop && handleStop(showConfirmStop)}>Stop Test</Button>
          </div>
        </div>
      </Modal>

      {/* Confirm Promote */}
      <Modal open={!!showConfirmPromote} onClose={() => setShowConfirmPromote(null)} title="Promote Winner" size="sm">
        <div className="space-y-6 pt-1">
          <div className="flex items-start gap-3.5 p-4 bg-amber-500/10 rounded-xl border border-amber-500/20">
            <AlertTriangle className="w-5 h-5 text-amber-400 shrink-0 mt-0.5" />
            <p className="text-[14px] text-amber-300">Variant {showConfirmPromote?.winner?.toUpperCase()} will be promoted to production.</p>
          </div>
          <div className="flex gap-3">
            <Button variant="ghost" className="flex-1" onClick={() => setShowConfirmPromote(null)}>Cancel</Button>
            <Button className="flex-1" loading={promoteWinner.isPending} onClick={() => showConfirmPromote && handlePromote(showConfirmPromote.test.id, showConfirmPromote.winner)}>Promote</Button>
          </div>
        </div>
      </Modal>
    </PageShell>
  )
}
