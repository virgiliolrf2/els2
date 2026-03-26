import { useState, useMemo } from 'react'
import {
  FlaskConical, Plus, GitCompare, Clock, Beaker, Search,
  CheckCircle, ArrowUp, ArrowDown, TrendingDown,
  Activity,
} from 'lucide-react'
import { motion } from 'framer-motion'
import PageShell from '@/components/layout/PageShell'
import Card from '@/components/ui/Card'
import Button from '@/components/ui/Button'
import Badge from '@/components/ui/Badge'
import Modal from '@/components/ui/Modal'
import Input from '@/components/ui/Input'
import { SkeletonStatsRow, SkeletonTable } from '@/components/ui/Skeleton'
import QueryErrorState from '@/components/ui/QueryErrorState'
import EmptyState from '@/components/ui/EmptyState'
import Sparkline from '@/components/experiments/Sparkline'
import { useToast } from '@/hooks/useToast'
import { fadeScale } from '@/utils/animations'
import { useExperiments, useCreateExperiment, useCompareExperiments, type Experiment } from '@/api/experiments'

type SortKey = 'name' | 'status' | 'loss' | 'accuracy' | 'date'
type SortDir = 'asc' | 'desc'

function SortHeader({ label, sortKeyName, sortKey, sortDir, onSort }: {
  label: string; sortKeyName: SortKey; sortKey: SortKey; sortDir: SortDir; onSort: (key: SortKey) => void
}) {
  const active = sortKey === sortKeyName
  return (
    <button
      className="flex items-center gap-1 text-[10px] font-bold text-gray-400 uppercase tracking-[0.08em] hover:text-gray-300 transition-colors"
      onClick={() => onSort(sortKeyName)}
    >
      {label}
      {active && (sortDir === 'asc' ? <ArrowUp className="w-3 h-3" /> : <ArrowDown className="w-3 h-3" />)}
    </button>
  )
}

const STATUS_PILL: Record<string, { dot: string; bg: string; text: string }> = {
  running:   { dot: 'bg-blue-500 animate-pulse', bg: 'bg-blue-500/10 border-blue-500/20', text: 'text-blue-400' },
  completed: { dot: 'bg-emerald-500', bg: 'bg-emerald-500/10 border-emerald-500/20', text: 'text-emerald-400' },
  failed:    { dot: 'bg-red-500', bg: 'bg-red-500/10 border-red-500/20', text: 'text-red-400' },
}

export default function Experiments() {
  const { data: experiments = [], isLoading, isError, error, refetch } = useExperiments()
  const createExp = useCreateExperiment()
  const compareExps = useCompareExperiments()
  const { showSuccess, showError } = useToast()

  const [showCreate, setShowCreate] = useState(false)
  const [showCompare, setShowCompare] = useState(false)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set())
  const [compareResults, setCompareResults] = useState<Experiment[] | null>(null)
  const [sortKey, setSortKey] = useState<SortKey>('date')
  const [sortDir, setSortDir] = useState<SortDir>('desc')
  const [searchQuery, setSearchQuery] = useState('')
  const [statusFilter, setStatusFilter] = useState('')

  const handleSort = (key: SortKey) => {
    if (sortKey === key) {
      setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'))
    } else {
      setSortKey(key)
      setSortDir('desc')
    }
  }

  const sorted = useMemo(() => {
    let arr = [...experiments]

    if (searchQuery) {
      const q = searchQuery.toLowerCase()
      arr = arr.filter((e) => e.name.toLowerCase().includes(q))
    }

    if (statusFilter) {
      arr = arr.filter((e) => e.status === statusFilter)
    }

    arr.sort((a, b) => {
      let cmp = 0
      switch (sortKey) {
        case 'name': cmp = a.name.localeCompare(b.name); break
        case 'status': cmp = a.status.localeCompare(b.status); break
        case 'loss': cmp = (a.metrics?.loss ?? Infinity) - (b.metrics?.loss ?? Infinity); break
        case 'accuracy': cmp = (a.metrics?.accuracy ?? 0) - (b.metrics?.accuracy ?? 0); break
        case 'date': cmp = a.created_at - b.created_at; break
      }
      return sortDir === 'asc' ? cmp : -cmp
    })
    return arr
  }, [experiments, sortKey, sortDir, searchQuery, statusFilter])

  const bestExp = useMemo(() => {
    const completed = experiments.filter((e) => e.status === 'completed' && e.metrics?.loss != null)
    if (completed.length === 0) return null
    return completed.reduce((best, e) => (e.metrics!.loss! < best.metrics!.loss! ? e : best))
  }, [experiments])

  const toggleSelect = (id: number) => {
    setSelectedIds((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id); else next.add(id)
      return next
    })
  }

  const toggleAll = () => {
    if (selectedIds.size === sorted.length) setSelectedIds(new Set())
    else setSelectedIds(new Set(sorted.map((e) => e.id)))
  }

  const handleCreate = () => {
    if (!name.trim()) return
    createExp.mutate({ name, description }, {
      onSuccess: () => { setShowCreate(false); setName(''); setDescription(''); showSuccess('Experiment created') },
      onError: (err) => showError(err.message),
    })
  }

  const handleCompare = () => {
    const ids = [...selectedIds]
    if (ids.length < 2) return
    compareExps.mutate(ids, {
      onSuccess: (data) => { setCompareResults(data); setShowCompare(true) },
      onError: (err) => showError(err.message),
    })
  }

  const runningCount = experiments.filter((e) => e.status === 'running').length
  const completedCount = experiments.filter((e) => e.status === 'completed').length
  const failedCount = experiments.filter((e) => e.status === 'failed').length

  if (isError) {
    return (
      <PageShell title="Experiment Lab" subtitle="Track, compare, and analyze your training runs.">
        <QueryErrorState error={error} onRetry={refetch} />
      </PageShell>
    )
  }

  if (isLoading) {
    return (
      <PageShell title="Experiment Lab" subtitle="Track, compare, and analyze your training runs.">
        <SkeletonStatsRow count={4} className="mb-6" />
        <SkeletonTable rows={5} cols={6} />
      </PageShell>
    )
  }

  return (
    <PageShell
      title="Experiment Lab"
      subtitle="Track, compare, and analyze your training runs."
      action={
        <div className="flex gap-2">
          {selectedIds.size >= 2 && (
            <Button variant="secondary" icon={<GitCompare className="w-4 h-4" />} onClick={handleCompare} loading={compareExps.isPending}>
              Compare ({selectedIds.size})
            </Button>
          )}
          <Button icon={<Plus className="w-4 h-4" />} onClick={() => setShowCreate(true)}>
            New Experiment
          </Button>
        </div>
      }
    >
      {experiments.length === 0 ? (
        <EmptyState
          icon={<FlaskConical className="w-7 h-7" />}
          title="No experiments yet"
          description="Create an experiment to start tracking your training runs."
          action={{ label: 'New Experiment', onClick: () => setShowCreate(true) }}
        />
      ) : (
        <motion.div {...fadeScale(0)} className="space-y-6">
          {/* Metric Cards Row — Lab Dashboard */}
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
            <motion.div {...fadeScale(0.02)}>
              <Card padding="sm">
                <div className="flex items-center gap-3">
                  <div className="w-10 h-10 rounded-xl bg-violet-500/10 flex items-center justify-center">
                    <Beaker className="w-5 h-5 text-violet-400" />
                  </div>
                  <div>
                    <p className="text-2xl font-display font-bold text-white">{experiments.length}</p>
                    <p className="text-[11px] text-gray-500 font-medium">Total Experiments</p>
                  </div>
                </div>
              </Card>
            </motion.div>

            <motion.div {...fadeScale(0.04)}>
              <Card padding="sm">
                <div className="flex items-center gap-3">
                  <div className="w-10 h-10 rounded-xl bg-blue-500/10 flex items-center justify-center relative">
                    <Activity className="w-5 h-5 text-blue-400" />
                    {runningCount > 0 && <span className="absolute -top-0.5 -right-0.5 w-2.5 h-2.5 bg-blue-500 rounded-full animate-ping" />}
                  </div>
                  <div>
                    <p className="text-2xl font-display font-bold text-blue-600">{runningCount}</p>
                    <p className="text-[11px] text-gray-500 font-medium">Running</p>
                  </div>
                </div>
              </Card>
            </motion.div>

            <motion.div {...fadeScale(0.06)}>
              <Card padding="sm">
                <div className="flex items-center gap-3">
                  <div className="w-10 h-10 rounded-xl bg-emerald-500/10 flex items-center justify-center">
                    <CheckCircle className="w-5 h-5 text-emerald-400" />
                  </div>
                  <div>
                    <p className="text-2xl font-display font-bold text-emerald-400">{completedCount}</p>
                    <p className="text-[11px] text-gray-500 font-medium">Completed</p>
                  </div>
                </div>
              </Card>
            </motion.div>

            <motion.div {...fadeScale(0.08)}>
              <Card padding="sm">
                <div className="flex items-center gap-3">
                  <div className="w-10 h-10 rounded-xl bg-amber-500/10 flex items-center justify-center">
                    <TrendingDown className="w-5 h-5 text-amber-400" />
                  </div>
                  <div>
                    <p className="text-2xl font-display font-bold text-white font-mono">
                      {bestExp ? Number(bestExp.metrics!.loss!).toFixed(4) : '--'}
                    </p>
                    <p className="text-[11px] text-gray-500 font-medium">Best Loss</p>
                  </div>
                  {bestExp && (
                    <span className="ml-auto text-[10px] text-amber-400 bg-amber-500/10 px-2 py-0.5 rounded-lg font-semibold truncate max-w-[80px]">
                      {bestExp.name}
                    </span>
                  )}
                </div>
              </Card>
            </motion.div>
          </div>

          {/* Search + Filter Toolbar */}
          <motion.div {...fadeScale(0.1)} className="flex items-center gap-3">
            <div className="relative flex-1 max-w-sm">
              <Search className="w-4 h-4 absolute left-3.5 top-1/2 -translate-y-1/2 text-gray-400" />
              <input
                type="text"
                placeholder="Search experiments..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="w-full pl-10 pr-4 py-2.5 rounded-xl border border-white/10 bg-surface-2 text-sm text-white placeholder:text-gray-500 focus:outline-none focus:ring-2 focus:ring-violet-500/20 focus:border-violet-500/40 transition-all"
              />
            </div>
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="px-4 py-2.5 rounded-xl border border-white/10 bg-surface-2 text-sm text-gray-400 focus:outline-none focus:ring-2 focus:ring-violet-500/20 focus:border-violet-500/40 transition-all cursor-pointer"
            >
              <option value="">All Status</option>
              <option value="running">Running</option>
              <option value="completed">Completed</option>
              <option value="failed">Failed</option>
            </select>
            <div className="ml-auto flex items-center gap-2 text-xs text-gray-400">
              <span>{sorted.length} of {experiments.length} shown</span>
            </div>
          </motion.div>

          {/* Experiment Table — Lab Notebook */}
          <motion.div {...fadeScale(0.12)}>
            <div className="bg-surface-2 rounded-2xl border border-white/10 overflow-hidden shadow-card">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-white/10 bg-violet-500/5">
                    <th className="py-3 px-4 text-left w-10">
                      <input
                        type="checkbox"
                        checked={selectedIds.size === sorted.length && sorted.length > 0}
                        onChange={toggleAll}
                        className="rounded border-gray-300 text-violet-600 focus:ring-violet-500"
                      />
                    </th>
                    <th className="py-3 px-2 text-center w-10">
                      <span className="text-[10px] font-bold text-gray-400 uppercase tracking-wider">#</span>
                    </th>
                    <th className="py-3 px-4 text-left"><SortHeader label="Experiment" sortKeyName="name" sortKey={sortKey} sortDir={sortDir} onSort={handleSort} /></th>
                    <th className="py-3 px-4 text-left"><SortHeader label="Status" sortKeyName="status" sortKey={sortKey} sortDir={sortDir} onSort={handleSort} /></th>
                    <th className="py-3 px-4 text-center hidden sm:table-cell">
                      <span className="text-[10px] font-bold text-gray-400 uppercase tracking-[0.08em]">Loss Curve</span>
                    </th>
                    <th className="py-3 px-4 text-right"><SortHeader label="Loss" sortKeyName="loss" sortKey={sortKey} sortDir={sortDir} onSort={handleSort} /></th>
                    <th className="py-3 px-4 text-right hidden sm:table-cell"><SortHeader label="Accuracy" sortKeyName="accuracy" sortKey={sortKey} sortDir={sortDir} onSort={handleSort} /></th>
                    <th className="py-3 px-4 text-right"><SortHeader label="Date" sortKeyName="date" sortKey={sortKey} sortDir={sortDir} onSort={handleSort} /></th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.06]">
                  {sorted.map((exp, idx) => {
                    const isSelected = selectedIds.has(exp.id)
                    const isBest = bestExp?.id === exp.id
                    const sparkData = exp.metrics_history
                      ? exp.metrics_history.map((m) => m.metrics?.loss ?? 0)
                      : exp.metrics?.loss != null
                        ? [exp.metrics.loss * 1.5, exp.metrics.loss * 1.2, exp.metrics.loss]
                        : []
                    const statusStyle = STATUS_PILL[exp.status] || STATUS_PILL.completed

                    return (
                      <tr
                        key={exp.id}
                        className={`transition-colors cursor-pointer ${
                          isBest ? 'bg-amber-500/5 hover:bg-amber-500/10' :
                          isSelected ? 'bg-violet-500/5 hover:bg-violet-500/10' :
                          'hover:bg-white/[0.06]'
                        }`}
                        onClick={() => toggleSelect(exp.id)}
                      >
                        <td className="py-3.5 px-4">
                          <input
                            type="checkbox"
                            checked={isSelected}
                            onChange={() => toggleSelect(exp.id)}
                            onClick={(e) => e.stopPropagation()}
                            className="rounded border-gray-300 text-violet-600 focus:ring-violet-500"
                          />
                        </td>
                        <td className="py-3.5 px-2 text-center">
                          <span className="text-xs font-mono text-gray-300">{String(idx + 1).padStart(2, '0')}</span>
                        </td>
                        <td className="py-3.5 px-4">
                          <div className="flex items-center gap-2">
                            <span className="font-medium text-white">{exp.name}</span>
                            {isBest && <Badge variant="success">best</Badge>}
                          </div>
                        </td>
                        <td className="py-3.5 px-4">
                          <span className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-xs font-medium border ${statusStyle.bg} ${statusStyle.text}`}>
                            <span className={`w-1.5 h-1.5 rounded-full ${statusStyle.dot}`} />
                            {exp.status}
                          </span>
                        </td>
                        <td className="py-3.5 px-4 hidden sm:table-cell">
                          <div className="flex justify-center"><Sparkline data={sparkData} /></div>
                        </td>
                        <td className="py-3.5 px-4 text-right">
                          <span className={`font-mono text-sm ${isBest ? 'text-emerald-400 font-bold' : 'text-white'}`}>
                            {exp.metrics?.loss != null ? Number(exp.metrics.loss).toFixed(4) : '--'}
                          </span>
                        </td>
                        <td className="py-3.5 px-4 text-right font-mono text-white hidden sm:table-cell">
                          {exp.metrics?.accuracy != null ? `${(Number(exp.metrics.accuracy) * 100).toFixed(1)}%` : '--'}
                        </td>
                        <td className="py-3.5 px-4 text-right">
                          <span className="text-xs text-gray-400 flex items-center gap-1 justify-end">
                            <Clock className="w-3 h-3" />
                            {new Date((exp.created_at || 0) * 1000).toLocaleDateString()}
                          </span>
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
              {sorted.length === 0 && (
                <div className="py-12 text-center text-sm text-gray-400">No experiments match your filters</div>
              )}
            </div>
          </motion.div>
        </motion.div>
      )}

      {/* Create Modal */}
      <Modal open={showCreate} onClose={() => setShowCreate(false)} title="New Experiment" size="sm">
        <div className="space-y-5 pt-1">
          <Input label="Name" value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. llama-7b-lora-r16" />
          <Input label="Description" value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Optional description..." />
          <Button onClick={handleCreate} className="w-full" loading={createExp.isPending} icon={<Plus className="w-4 h-4" />}>
            Create Experiment
          </Button>
        </div>
      </Modal>

      {/* Compare Modal */}
      <Modal open={showCompare} onClose={() => { setShowCompare(false); setCompareResults(null) }} title="Compare Experiments" size="lg">
        {compareResults && (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-white/10">
                  <th className="py-3 px-4 text-left text-xs font-semibold text-gray-500 uppercase">Experiment</th>
                  <th className="py-3 px-4 text-left text-xs font-semibold text-gray-500 uppercase">Status</th>
                  <th className="py-3 px-4 text-right text-xs font-semibold text-gray-500 uppercase">Loss</th>
                  <th className="py-3 px-4 text-right text-xs font-semibold text-gray-500 uppercase">Accuracy</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.06]">
                {compareResults.map((exp) => (
                  <tr key={exp.id} className="hover:bg-white/[0.06]">
                    <td className="py-3 px-4 font-medium text-white">{exp.name}</td>
                    <td className="py-3 px-4">
                      <div className="flex items-center gap-2">
                        <div className={`w-1.5 h-1.5 rounded-full ${STATUS_PILL[exp.status]?.dot || 'bg-gray-400'}`} />
                        <span className="text-xs">{exp.status}</span>
                      </div>
                    </td>
                    <td className="py-3 px-4 text-right font-mono">{exp.metrics?.loss != null ? Number(exp.metrics.loss).toFixed(4) : '--'}</td>
                    <td className="py-3 px-4 text-right font-mono">{exp.metrics?.accuracy != null ? `${(Number(exp.metrics.accuracy) * 100).toFixed(1)}%` : '--'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Modal>
    </PageShell>
  )
}
