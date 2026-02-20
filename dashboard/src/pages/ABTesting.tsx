import { useState } from 'react'
import {
  GitMerge, Plus, Trophy, CheckCircle, XCircle,
  AlertTriangle, Square, ArrowUp, ArrowDown,
} from 'lucide-react'
import { motion } from 'framer-motion'
import PageShell from '@/components/layout/PageShell'
import Card from '@/components/ui/Card'
import Button from '@/components/ui/Button'
import Modal from '@/components/ui/Modal'
import Input from '@/components/ui/Input'
import Badge from '@/components/ui/Badge'
import Spinner from '@/components/ui/Spinner'
import EmptyState from '@/components/ui/EmptyState'
import Toast from '@/components/ui/Toast'
import { useToast } from '@/hooks/useToast'
import { slideIn } from '@/utils/animations'
import {
  useABTests, useABTest, useCreateABTest,
  useUpdateABTest, usePromoteABWinner, type ABTest,
} from '@/api/ab_testing'
import { useRegistryModels } from '@/api/registry'

export default function ABTesting() {
  const { data: tests = [], isLoading } = useABTests()
  const { data: registryModels = [] } = useRegistryModels()
  const createTest = useCreateABTest()
  const updateTest = useUpdateABTest()
  const promoteWinner = usePromoteABWinner()
  const { toast, showSuccess, showError } = useToast()

  const [showCreate, setShowCreate] = useState(false)
  const [selectedTestId, setSelectedTestId] = useState<number | null>(null)
  const [showConfirmStop, setShowConfirmStop] = useState<ABTest | null>(null)
  const [showConfirmPromote, setShowConfirmPromote] = useState<{ test: ABTest; winner: string } | null>(null)
  const [name, setName] = useState('')
  const [modelAId, setModelAId] = useState<number | null>(null)
  const [modelBId, setModelBId] = useState<number | null>(null)
  const [trafficSplit, setTrafficSplit] = useState(50)

  // Auto-select first test
  const activeTestId = selectedTestId ?? (tests.length > 0 ? tests[0].id : null)
  const { data: detailTest } = useABTest(activeTestId || 0)
  const detail = detailTest || tests.find((t) => t.id === activeTestId) || null

  const handleCreate = () => {
    if (!name.trim() || !modelAId || !modelBId) return
    createTest.mutate(
      { name, model_a_id: modelAId, model_b_id: modelBId, traffic_split: trafficSplit / 100 },
      {
        onSuccess: () => {
          setShowCreate(false)
          setName('')
          setModelAId(null)
          setModelBId(null)
          setTrafficSplit(50)
          showSuccess('A/B test created')
        },
        onError: (err) => showError(err.message),
      },
    )
  }

  const handleStop = (test: ABTest) => {
    updateTest.mutate(
      { id: test.id, status: 'stopped' },
      {
        onSuccess: () => {
          setShowConfirmStop(null)
          showSuccess('Test stopped')
        },
        onError: (err) => showError(err.message),
      },
    )
  }

  const handlePromote = (testId: number, winner: string) => {
    promoteWinner.mutate(
      { id: testId, winner },
      {
        onSuccess: () => {
          setShowConfirmPromote(null)
          showSuccess(`Variant ${winner.toUpperCase()} promoted`)
        },
        onError: (err) => showError(err.message),
      },
    )
  }

  // Determine winner for metrics
  const metricsA = detail?.metrics?.a
  const metricsB = detail?.metrics?.b
  const aSuccessRate = metricsA?.success_rate ?? 0
  const bSuccessRate = metricsB?.success_rate ?? 0
  const aLatency = metricsA?.avg_latency ?? Infinity
  const bLatency = metricsB?.avg_latency ?? Infinity
  const suggestedWinner = bSuccessRate > aSuccessRate && bLatency <= aLatency ? 'b' : aSuccessRate > bSuccessRate ? 'a' : null

  if (isLoading) {
    return (
      <PageShell title="A/B Testing" subtitle="Compare model variants with live traffic splitting.">
        <div className="flex items-center justify-center py-32"><Spinner size="lg" /></div>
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
      <Toast toast={toast} />

      {tests.length === 0 ? (
        <EmptyState
          icon={<GitMerge className="w-7 h-7" />}
          title="No A/B tests yet"
          description="Create an A/B test to compare two model variants with live traffic."
          action={{ label: 'New A/B Test', onClick: () => setShowCreate(true) }}
        />
      ) : (
        <>
          {/* Test selector */}
          <motion.div {...slideIn(0)} className="flex items-center gap-2 mb-6 overflow-x-auto pb-1">
            {tests.map((test) => (
              <button
                key={test.id}
                onClick={() => setSelectedTestId(test.id)}
                className={`px-4 py-2 rounded-xl text-sm font-medium transition-all whitespace-nowrap ${
                  activeTestId === test.id
                    ? 'bg-brand-50 text-brand-700 border border-brand-200'
                    : 'bg-gray-100 text-gray-600 hover:bg-gray-200 border border-transparent'
                }`}
              >
                {test.name}
                {test.winner && <Trophy className="w-3 h-3 inline ml-1 text-amber-500" />}
              </button>
            ))}
          </motion.div>

          {detail && (
            <div className="space-y-6">
              {/* Variant Cards — Side by Side */}
              <motion.div {...slideIn(0.05)} className="grid grid-cols-1 sm:grid-cols-2 gap-6">
                {/* Variant A */}
                <div className={`rounded-2xl border-2 p-6 ${
                  detail.winner === 'a' ? 'border-emerald-300 bg-emerald-50/30' : 'border-blue-200 bg-blue-50/20'
                }`}>
                  <div className="flex items-center justify-between mb-5">
                    <div>
                      <p className="text-xs font-semibold text-gray-400 uppercase">Variant A</p>
                      <p className="text-sm font-bold text-gray-900">{detail.model_a_name || `Model #${detail.model_a_id}`}</p>
                      <Badge variant="default">Control</Badge>
                    </div>
                    {detail.winner === 'a' && <Trophy className="w-5 h-5 text-emerald-500" />}
                  </div>
                  <div className="space-y-3 text-sm">
                    <div className="flex justify-between">
                      <span className="text-gray-500">Requests</span>
                      <span className="font-mono font-medium text-gray-900">{(metricsA?.total_requests ?? 0).toLocaleString()}</span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-gray-500">Success</span>
                      <span className="font-mono font-medium text-gray-900">
                        {((metricsA?.success_rate ?? 0) * 100).toFixed(1)}%
                        {aSuccessRate > bSuccessRate && <span className="ml-1 text-emerald-500 text-xs">★</span>}
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-gray-500">Latency</span>
                      <span className="font-mono font-medium text-gray-900">
                        {(metricsA?.avg_latency ?? 0).toFixed(0)}ms
                        {aLatency < bLatency && <span className="ml-1 text-emerald-500 text-xs">★</span>}
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-gray-500">Errors</span>
                      <span className="font-mono font-medium text-gray-900">{((metricsA?.error_rate ?? 0) * 100).toFixed(1)}%</span>
                    </div>
                  </div>
                  {detail.status === 'running' && (
                    <div className="mt-5">
                      <Button
                        size="sm"
                        onClick={() => setShowConfirmPromote({ test: detail, winner: 'a' })}
                        icon={<Trophy className="w-3.5 h-3.5" />}
                      >
                        Promote A
                      </Button>
                    </div>
                  )}
                </div>

                {/* Variant B */}
                <div className={`rounded-2xl border-2 p-6 ${
                  detail.winner === 'b' ? 'border-emerald-300 bg-emerald-50/30' : 'border-violet-200 bg-violet-50/20'
                }`}>
                  <div className="flex items-center justify-between mb-5">
                    <div>
                      <p className="text-xs font-semibold text-gray-400 uppercase">Variant B</p>
                      <p className="text-sm font-bold text-gray-900">{detail.model_b_name || `Model #${detail.model_b_id}`}</p>
                      <Badge variant="default">Challenger</Badge>
                    </div>
                    {detail.winner === 'b' && <Trophy className="w-5 h-5 text-emerald-500" />}
                  </div>
                  <div className="space-y-3 text-sm">
                    <div className="flex justify-between">
                      <span className="text-gray-500">Requests</span>
                      <span className="font-mono font-medium text-gray-900">{(metricsB?.total_requests ?? 0).toLocaleString()}</span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-gray-500">Success</span>
                      <span className="font-mono font-medium text-gray-900">
                        {((metricsB?.success_rate ?? 0) * 100).toFixed(1)}%
                        {bSuccessRate > aSuccessRate && <span className="ml-1 text-emerald-500 text-xs">★</span>}
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-gray-500">Latency</span>
                      <span className="font-mono font-medium text-gray-900">
                        {(metricsB?.avg_latency ?? 0).toFixed(0)}ms
                        {bLatency < aLatency && <span className="ml-1 text-emerald-500 text-xs">★</span>}
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-gray-500">Errors</span>
                      <span className="font-mono font-medium text-gray-900">{((metricsB?.error_rate ?? 0) * 100).toFixed(1)}%</span>
                    </div>
                  </div>
                  {detail.status === 'running' && (
                    <div className="mt-5 flex gap-2">
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => setShowConfirmPromote({ test: detail, winner: 'b' })}
                        icon={<Trophy className="w-3.5 h-3.5" />}
                      >
                        Promote B
                      </Button>
                      {suggestedWinner === 'b' && (
                        <Badge variant="success">BETTER</Badge>
                      )}
                    </div>
                  )}
                </div>
              </motion.div>

              {/* Traffic Split Bar */}
              <motion.div {...slideIn(0.1)}>
                <Card className="!p-5">
                  <h3 className="text-sm font-semibold text-gray-700 mb-3">Traffic Split</h3>
                  <div className="flex h-4 rounded-full overflow-hidden">
                    <div
                      className="bg-blue-500 transition-all"
                      style={{ width: `${Math.round((1 - (detail.traffic_split || 0.5)) * 100)}%` }}
                    />
                    <div
                      className="bg-violet-500 transition-all"
                      style={{ width: `${Math.round((detail.traffic_split || 0.5) * 100)}%` }}
                    />
                  </div>
                  <div className="flex justify-between mt-2 text-xs text-gray-500">
                    <span className="flex items-center gap-1">
                      <div className="w-2 h-2 rounded-full bg-blue-500" />
                      A: {Math.round((1 - (detail.traffic_split || 0.5)) * 100)}%
                    </span>
                    <span className="flex items-center gap-1">
                      <div className="w-2 h-2 rounded-full bg-violet-500" />
                      B: {Math.round((detail.traffic_split || 0.5) * 100)}%
                    </span>
                  </div>
                </Card>
              </motion.div>

              {/* Metrics Table with Delta */}
              {metricsA && metricsB && (
                <motion.div {...slideIn(0.15)}>
                  <Card className="!p-5">
                    <h3 className="text-sm font-semibold text-gray-700 mb-4">Metrics Comparison</h3>
                    <div className="overflow-x-auto">
                      <table className="w-full text-sm">
                        <thead>
                          <tr className="border-b border-gray-200">
                            <th className="py-2 px-4 text-left text-xs font-semibold text-gray-500 uppercase">Metric</th>
                            <th className="py-2 px-4 text-right text-xs font-semibold text-gray-500 uppercase">A</th>
                            <th className="py-2 px-4 text-right text-xs font-semibold text-gray-500 uppercase">B</th>
                            <th className="py-2 px-4 text-right text-xs font-semibold text-gray-500 uppercase">Delta</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-gray-100">
                          {[
                            { label: 'Success Rate', a: aSuccessRate * 100, b: bSuccessRate * 100, fmt: (v: number) => `${v.toFixed(1)}%`, higher: true },
                            { label: 'Avg Latency', a: metricsA.avg_latency, b: metricsB.avg_latency, fmt: (v: number) => `${v.toFixed(0)}ms`, higher: false },
                            { label: 'Error Rate', a: (metricsA.error_rate ?? 0) * 100, b: (metricsB.error_rate ?? 0) * 100, fmt: (v: number) => `${v.toFixed(1)}%`, higher: false },
                            { label: 'Total Tokens', a: metricsA.total_tokens, b: metricsB.total_tokens, fmt: (v: number) => v.toLocaleString(), higher: true },
                          ].map((row) => {
                            const delta = row.b - row.a
                            const isBetter = row.higher ? delta > 0 : delta < 0
                            return (
                              <tr key={row.label} className="hover:bg-gray-50">
                                <td className="py-2 px-4 font-medium text-gray-700">{row.label}</td>
                                <td className="py-2 px-4 text-right font-mono">{row.fmt(row.a)}</td>
                                <td className="py-2 px-4 text-right font-mono">{row.fmt(row.b)}</td>
                                <td className={`py-2 px-4 text-right font-mono flex items-center justify-end gap-1 ${
                                  delta === 0 ? 'text-gray-400' : isBetter ? 'text-emerald-600' : 'text-red-600'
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

              {/* Stop button */}
              {detail.status === 'running' && (
                <motion.div {...slideIn(0.2)}>
                  <Button
                    variant="danger"
                    size="sm"
                    icon={<Square className="w-3.5 h-3.5" />}
                    onClick={() => setShowConfirmStop(detail)}
                  >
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
            <label className="block text-[13px] font-semibold text-gray-700 mb-2">Model A (Control)</label>
            {registryModels.length === 0 ? (
              <p className="text-sm text-gray-400">No models in registry.</p>
            ) : (
              <div className="space-y-2 max-h-36 overflow-y-auto">
                {registryModels.filter((m) => m.stage === 'production' || m.stage === 'staging').map((model) => (
                  <button
                    key={model.id}
                    onClick={() => setModelAId(model.id)}
                    className={`w-full text-left px-4 py-3 rounded-xl border-2 transition-all ${
                      modelAId === model.id ? 'border-brand-500 bg-brand-50' : 'border-gray-200 hover:border-gray-300'
                    }`}
                  >
                    <span className="text-sm font-medium text-gray-900">{model.name}</span>
                    <span className="text-xs text-gray-400 ml-2">v{model.version} &middot; {model.stage}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
          <div>
            <label className="block text-[13px] font-semibold text-gray-700 mb-2">Model B (Challenger)</label>
            <div className="space-y-2 max-h-36 overflow-y-auto">
              {registryModels.filter((m) => m.id !== modelAId && (m.stage === 'production' || m.stage === 'staging')).map((model) => (
                <button
                  key={model.id}
                  onClick={() => setModelBId(model.id)}
                  className={`w-full text-left px-4 py-3 rounded-xl border-2 transition-all ${
                    modelBId === model.id ? 'border-brand-500 bg-brand-50' : 'border-gray-200 hover:border-gray-300'
                  }`}
                >
                  <span className="text-sm font-medium text-gray-900">{model.name}</span>
                  <span className="text-xs text-gray-400 ml-2">v{model.version} &middot; {model.stage}</span>
                </button>
              ))}
            </div>
          </div>
          <div>
            <label className="block text-[13px] font-semibold text-gray-700 mb-2">
              Traffic to Variant B: {trafficSplit}%
            </label>
            <input type="range" min="5" max="95" step="5" value={trafficSplit} onChange={(e) => setTrafficSplit(Number(e.target.value))} className="w-full accent-brand-500" />
            <div className="flex justify-between text-xs text-gray-400 mt-1">
              <span>A: {100 - trafficSplit}%</span>
              <span>B: {trafficSplit}%</span>
            </div>
          </div>
          <Button onClick={handleCreate} className="w-full" loading={createTest.isPending} disabled={!name.trim() || !modelAId || !modelBId} icon={<GitMerge className="w-4 h-4" />}>
            Create Test
          </Button>
        </div>
      </Modal>

      {/* Confirm Stop */}
      <Modal open={!!showConfirmStop} onClose={() => setShowConfirmStop(null)} title="Stop A/B Test" size="sm">
        <div className="space-y-6 pt-1">
          <div className="flex items-start gap-3.5 p-4 bg-red-50 rounded-xl border border-red-200">
            <AlertTriangle className="w-5 h-5 text-red-600 shrink-0 mt-0.5" />
            <p className="text-[14px] text-red-700">This will stop the test and freeze all metrics.</p>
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
          <div className="flex items-start gap-3.5 p-4 bg-amber-50 rounded-xl border border-amber-200">
            <AlertTriangle className="w-5 h-5 text-amber-600 shrink-0 mt-0.5" />
            <p className="text-[14px] text-amber-700">
              Variant {showConfirmPromote?.winner?.toUpperCase()} will be promoted to production.
            </p>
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
