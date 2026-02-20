import { useState, useMemo } from 'react'
import {
  FlaskConical, Plus, GitCompare, Clock,
  CheckCircle, XCircle, Play, ArrowUp, ArrowDown,
} from 'lucide-react'
import { motion } from 'framer-motion'
import PageShell from '@/components/layout/PageShell'
import Button from '@/components/ui/Button'
import Modal from '@/components/ui/Modal'
import Input from '@/components/ui/Input'
import Spinner from '@/components/ui/Spinner'
import EmptyState from '@/components/ui/EmptyState'
import Toast from '@/components/ui/Toast'
import Sparkline from '@/components/experiments/Sparkline'
import { useToast } from '@/hooks/useToast'
import { fadeScale } from '@/utils/animations'
import { useExperiments, useCreateExperiment, useCompareExperiments, type Experiment } from '@/api/experiments'

type SortKey = 'name' | 'status' | 'loss' | 'accuracy' | 'date'
type SortDir = 'asc' | 'desc'

const STATUS_DOT: Record<string, string> = {
  running:   'bg-blue-500 animate-pulse',
  completed: 'bg-emerald-500',
  failed:    'bg-red-500',
}

const STATUS_LABEL: Record<string, string> = {
  running:   'running',
  completed: 'done',
  failed:    'failed',
}

export default function Experiments() {
  const { data: experiments = [], isLoading } = useExperiments()
  const createExp = useCreateExperiment()
  const compareExps = useCompareExperiments()
  const { toast, showSuccess, showError } = useToast()

  const [showCreate, setShowCreate] = useState(false)
  const [showCompare, setShowCompare] = useState(false)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set())
  const [compareResults, setCompareResults] = useState<Experiment[] | null>(null)
  const [sortKey, setSortKey] = useState<SortKey>('date')
  const [sortDir, setSortDir] = useState<SortDir>('desc')

  const handleSort = (key: SortKey) => {
    if (sortKey === key) {
      setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'))
    } else {
      setSortKey(key)
      setSortDir('desc')
    }
  }

  const sorted = useMemo(() => {
    const arr = [...experiments]
    arr.sort((a, b) => {
      let cmp = 0
      switch (sortKey) {
        case 'name':
          cmp = a.name.localeCompare(b.name)
          break
        case 'status':
          cmp = a.status.localeCompare(b.status)
          break
        case 'loss':
          cmp = (a.metrics?.loss ?? Infinity) - (b.metrics?.loss ?? Infinity)
          break
        case 'accuracy':
          cmp = (a.metrics?.accuracy ?? 0) - (b.metrics?.accuracy ?? 0)
          break
        case 'date':
          cmp = a.created_at - b.created_at
          break
      }
      return sortDir === 'asc' ? cmp : -cmp
    })
    return arr
  }, [experiments, sortKey, sortDir])

  const toggleSelect = (id: number) => {
    setSelectedIds((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const toggleAll = () => {
    if (selectedIds.size === experiments.length) {
      setSelectedIds(new Set())
    } else {
      setSelectedIds(new Set(experiments.map((e) => e.id)))
    }
  }

  const handleCreate = () => {
    if (!name.trim()) return
    createExp.mutate({ name, description }, {
      onSuccess: () => {
        setShowCreate(false)
        setName('')
        setDescription('')
        showSuccess('Experiment created')
      },
      onError: (err) => showError(err.message),
    })
  }

  const handleCompare = () => {
    const ids = [...selectedIds]
    if (ids.length < 2) return
    compareExps.mutate(ids, {
      onSuccess: (data) => {
        setCompareResults(data)
        setShowCompare(true)
      },
      onError: (err) => showError(err.message),
    })
  }

  function SortHeader({ label, sortKeyName }: { label: string; sortKeyName: SortKey }) {
    const active = sortKey === sortKeyName
    return (
      <button
        className="flex items-center gap-1 text-xs font-semibold text-gray-500 uppercase tracking-wider hover:text-gray-700"
        onClick={() => handleSort(sortKeyName)}
      >
        {label}
        {active && (sortDir === 'asc' ? <ArrowUp className="w-3 h-3" /> : <ArrowDown className="w-3 h-3" />)}
      </button>
    )
  }

  if (isLoading) {
    return (
      <PageShell title="Experiments" subtitle="Track, compare, and analyze your training runs.">
        <div className="flex items-center justify-center py-32"><Spinner size="lg" /></div>
      </PageShell>
    )
  }

  return (
    <PageShell
      title="Experiments"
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
      <Toast toast={toast} />

      {experiments.length === 0 ? (
        <EmptyState
          icon={<FlaskConical className="w-7 h-7" />}
          title="No experiments yet"
          description="Create an experiment to start tracking your training runs."
          action={{ label: 'New Experiment', onClick: () => setShowCreate(true) }}
        />
      ) : (
        <motion.div {...fadeScale(0)}>
          <div className="bg-white rounded-2xl border border-gray-200 overflow-hidden">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-gray-200 bg-gray-50/80">
                  <th className="py-3 px-4 text-left w-10">
                    <input
                      type="checkbox"
                      checked={selectedIds.size === experiments.length && experiments.length > 0}
                      onChange={toggleAll}
                      className="rounded border-gray-300 text-brand-600 focus:ring-brand-500"
                    />
                  </th>
                  <th className="py-3 px-4 text-left"><SortHeader label="Name" sortKeyName="name" /></th>
                  <th className="py-3 px-4 text-left"><SortHeader label="Status" sortKeyName="status" /></th>
                  <th className="py-3 px-4 text-center hidden sm:table-cell">
                    <span className="text-xs font-semibold text-gray-500 uppercase tracking-wider">Loss Trend</span>
                  </th>
                  <th className="py-3 px-4 text-right"><SortHeader label="Loss" sortKeyName="loss" /></th>
                  <th className="py-3 px-4 text-right hidden sm:table-cell"><SortHeader label="Acc" sortKeyName="accuracy" /></th>
                  <th className="py-3 px-4 text-right"><SortHeader label="Date" sortKeyName="date" /></th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {sorted.map((exp) => {
                  const isSelected = selectedIds.has(exp.id)
                  // Build fake sparkline data from metrics_history or just loss
                  const sparkData = exp.metrics_history
                    ? exp.metrics_history.map((m) => m.metrics?.loss ?? 0)
                    : exp.metrics?.loss != null
                      ? [exp.metrics.loss * 1.5, exp.metrics.loss * 1.2, exp.metrics.loss]
                      : []

                  return (
                    <tr
                      key={exp.id}
                      className={`hover:bg-gray-50/70 transition-colors cursor-pointer ${isSelected ? 'bg-brand-50/30' : ''}`}
                      onClick={() => toggleSelect(exp.id)}
                    >
                      <td className="py-3 px-4">
                        <input
                          type="checkbox"
                          checked={isSelected}
                          onChange={() => toggleSelect(exp.id)}
                          onClick={(e) => e.stopPropagation()}
                          className="rounded border-gray-300 text-brand-600 focus:ring-brand-500"
                        />
                      </td>
                      <td className="py-3 px-4">
                        <span className="font-medium text-gray-900">{exp.name}</span>
                      </td>
                      <td className="py-3 px-4">
                        <div className="flex items-center gap-2">
                          <div className={`w-1.5 h-1.5 rounded-full ${STATUS_DOT[exp.status] || 'bg-gray-400'}`} />
                          <span className="text-xs text-gray-600">{STATUS_LABEL[exp.status] || exp.status}</span>
                        </div>
                      </td>
                      <td className="py-3 px-4 hidden sm:table-cell">
                        <div className="flex justify-center">
                          <Sparkline data={sparkData} />
                        </div>
                      </td>
                      <td className="py-3 px-4 text-right font-mono text-gray-900">
                        {exp.metrics?.loss != null ? Number(exp.metrics.loss).toFixed(4) : '--'}
                      </td>
                      <td className="py-3 px-4 text-right font-mono text-gray-900 hidden sm:table-cell">
                        {exp.metrics?.accuracy != null ? `${(Number(exp.metrics.accuracy) * 100).toFixed(1)}%` : '--'}
                      </td>
                      <td className="py-3 px-4 text-right">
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
          </div>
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
                <tr className="border-b border-gray-200">
                  <th className="py-3 px-4 text-left text-xs font-semibold text-gray-500 uppercase">Experiment</th>
                  <th className="py-3 px-4 text-left text-xs font-semibold text-gray-500 uppercase">Status</th>
                  <th className="py-3 px-4 text-right text-xs font-semibold text-gray-500 uppercase">Loss</th>
                  <th className="py-3 px-4 text-right text-xs font-semibold text-gray-500 uppercase">Accuracy</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {compareResults.map((exp) => (
                  <tr key={exp.id} className="hover:bg-gray-50">
                    <td className="py-3 px-4 font-medium text-gray-900">{exp.name}</td>
                    <td className="py-3 px-4">
                      <div className="flex items-center gap-2">
                        <div className={`w-1.5 h-1.5 rounded-full ${STATUS_DOT[exp.status] || 'bg-gray-400'}`} />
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
