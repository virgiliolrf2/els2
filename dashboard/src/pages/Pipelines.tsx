import { useState } from 'react'
import {
  Workflow, Plus, Play, CheckCircle, XCircle,
  Trash2, AlertTriangle, ArrowRight, Clock, GitBranch,
} from 'lucide-react'
import { motion } from 'framer-motion'
import PageShell from '@/components/layout/PageShell'
import Card from '@/components/ui/Card'
import Button from '@/components/ui/Button'
import Modal from '@/components/ui/Modal'
import Input from '@/components/ui/Input'
import Badge from '@/components/ui/Badge'
import { SkeletonCard, SkeletonList } from '@/components/ui/Skeleton'
import QueryErrorState from '@/components/ui/QueryErrorState'
import EmptyState from '@/components/ui/EmptyState'
import PipelineFlow, { StepBadge } from '@/components/pipelines/PipelineFlow'
import { useToast } from '@/hooks/useToast'
import { fadeScale } from '@/utils/animations'
import {
  usePipelines, usePipelineTemplates, useCreatePipeline,
  useRunPipeline, useDeletePipeline, type Pipeline,
} from '@/api/pipelines'

export default function Pipelines() {
  const { data: pipelines = [], isLoading, isError, error, refetch } = usePipelines()
  const { data: templates = {} } = usePipelineTemplates()
  const createPipeline = useCreatePipeline()
  const runPipeline = useRunPipeline()
  const deletePipeline = useDeletePipeline()
  const { showSuccess, showError } = useToast()

  const [showCreate, setShowCreate] = useState(false)
  const [selectedPipeline, setSelectedPipeline] = useState<Pipeline | null>(null)
  const [showConfirmDelete, setShowConfirmDelete] = useState<Pipeline | null>(null)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [selectedTemplate, setSelectedTemplate] = useState('fine-tune-deploy')

  const activePipeline = selectedPipeline ?? (pipelines.length > 0 ? pipelines[0] : null)

  const handleCreate = () => {
    if (!name.trim()) return
    createPipeline.mutate(
      { name, description, template: selectedTemplate },
      {
        onSuccess: () => { setShowCreate(false); setName(''); setDescription(''); showSuccess('Pipeline created') },
        onError: (err) => showError(err.message),
      },
    )
  }

  const handleRun = (pipelineId: number) => {
    runPipeline.mutate(pipelineId, {
      onSuccess: () => showSuccess('Pipeline run started'),
      onError: (err) => showError(err.message),
    })
  }

  const handleDelete = (pipeline: Pipeline) => {
    deletePipeline.mutate(pipeline.id, {
      onSuccess: () => { setShowConfirmDelete(null); if (activePipeline?.id === pipeline.id) setSelectedPipeline(null); showSuccess('Pipeline deleted') },
      onError: (err) => showError(err.message),
    })
  }

  const latestRun = activePipeline?.runs?.[0]

  if (isError) {
    return (
      <PageShell title="ML Pipelines" subtitle="Automate your ML workflows from data to deployment.">
        <QueryErrorState error={error} onRetry={refetch} />
      </PageShell>
    )
  }

  if (isLoading) {
    return (
      <PageShell title="ML Pipelines" subtitle="Automate your ML workflows from data to deployment.">
        <div className="flex gap-6">
          <SkeletonList rows={3} className="w-64 shrink-0" />
          <SkeletonCard className="flex-1" />
        </div>
      </PageShell>
    )
  }

  return (
    <PageShell
      title="ML Pipelines"
      subtitle="Automate your ML workflows from data to deployment."
      action={
        <Button icon={<Plus className="w-4 h-4" />} onClick={() => setShowCreate(true)}>
          New Pipeline
        </Button>
      }
    >
      {pipelines.length === 0 ? (
        <EmptyState
          icon={<Workflow className="w-7 h-7" />}
          title="No pipelines yet"
          description="Create a pipeline from a template to automate your ML workflow."
          action={{ label: 'New Pipeline', onClick: () => setShowCreate(true) }}
        />
      ) : (
        <div className="flex flex-col lg:flex-row gap-6">
          {/* Sidebar — Pipeline list */}
          <motion.div {...fadeScale(0)} className="lg:w-64 shrink-0">
            <div className="space-y-1.5">
              {pipelines.map((p) => (
                <button
                  key={p.id}
                  onClick={() => setSelectedPipeline(p)}
                  className={`w-full text-left px-4 py-3 rounded-xl transition-all ${
                    activePipeline?.id === p.id
                      ? 'bg-brand-gradient text-white shadow-brand-sm'
                      : 'bg-surface-2 border border-white/[0.06] text-gray-300 hover:border-white/10 hover:shadow-soft'
                  }`}
                >
                  <div className="flex items-center gap-2">
                    <GitBranch className={`w-4 h-4 ${activePipeline?.id === p.id ? 'text-white/80' : 'text-gray-400'}`} />
                    <span className="text-sm font-medium truncate">{p.name}</span>
                  </div>
                  <div className={`flex items-center gap-2 mt-1 text-xs ${activePipeline?.id === p.id ? 'text-white/60' : 'text-gray-400'}`}>
                    <span className={`w-1.5 h-1.5 rounded-full ${p.status === 'active' ? 'bg-emerald-400' : 'bg-gray-300'}`} />
                    {p.status} &middot; {p.runs?.length ?? 0} runs
                  </div>
                </button>
              ))}
            </div>
          </motion.div>

          {/* Main content */}
          {activePipeline && (
            <div className="flex-1 space-y-6">
              {/* Flow visualization card — blueprint feel */}
              <motion.div {...fadeScale(0.05)}>
                <Card className="!p-0 overflow-hidden">
                  {/* Blueprint Schematic Header — Indigo identity */}
                  <div className="relative overflow-hidden">
                    <div className="absolute inset-0 bg-gradient-to-r from-indigo-950 via-slate-900 to-indigo-950" />
                    <div className="absolute inset-0 bg-swarm opacity-20" />
                    <div className="absolute top-0 left-1/3 w-32 h-32 bg-indigo-500/10 rounded-full blur-[60px]" />
                    <div className="relative px-6 py-4 flex items-center justify-between">
                      <div>
                        <div className="flex items-center gap-2 mb-0.5">
                          <GitBranch className="w-4 h-4 text-indigo-400" />
                          <h3 className="text-sm font-display font-semibold text-white">{activePipeline.name}</h3>
                          <span className="text-[10px] font-mono text-indigo-300/50 bg-indigo-500/10 px-2 py-0.5 rounded">
                            {activePipeline.steps?.length ?? 0} steps
                          </span>
                        </div>
                        {activePipeline.description && (
                          <p className="text-xs text-indigo-200/50 mt-0.5">{activePipeline.description}</p>
                        )}
                      </div>
                      <div className="flex gap-2">
                        <Button
                          size="sm"
                          icon={<Play className="w-3.5 h-3.5" />}
                          onClick={() => handleRun(activePipeline.id)}
                          loading={runPipeline.isPending}
                        >
                          Run Now
                        </Button>
                        <Button
                          size="sm" variant="danger"
                          icon={<Trash2 className="w-3.5 h-3.5" />}
                          onClick={() => setShowConfirmDelete(activePipeline)}
                        >
                          Delete
                        </Button>
                      </div>
                    </div>
                  </div>

                  {/* Flow diagram area — Blueprint grid background */}
                  <div className="p-6 bg-[linear-gradient(rgba(99,102,241,0.03)_1px,transparent_1px),linear-gradient(90deg,rgba(99,102,241,0.03)_1px,transparent_1px)] bg-[size:20px_20px] overflow-x-auto border-t border-indigo-100/30">
                    <PipelineFlow
                      steps={activePipeline.steps}
                      stepResults={latestRun?.step_results}
                    />
                  </div>
                </Card>
              </motion.div>

              {/* Run History — Timeline style */}
              {activePipeline.runs && activePipeline.runs.length > 0 && (
                <motion.div {...fadeScale(0.1)}>
                  <Card>
                    <h3 className="text-sm font-display font-semibold text-white mb-4 flex items-center gap-2">
                      <Clock className="w-4 h-4 text-gray-400" />
                      Run History
                    </h3>
                    <div className="relative pl-6 space-y-4">
                      {/* Vertical timeline line */}
                      <div className="absolute left-[11px] top-1 bottom-1 w-0.5 bg-white/10 rounded-full" />

                      {activePipeline.runs.map((run) => {
                        const isSuccess = run.status === 'completed'
                        const isFailed = run.status === 'failed'
                        return (
                          <div key={run.id} className="relative flex items-start gap-3">
                            {/* Timeline dot */}
                            <div className={`absolute -left-6 top-1 w-3 h-3 rounded-full border-2 border-white ${
                              isSuccess ? 'bg-emerald-500' : isFailed ? 'bg-red-500' : 'bg-blue-500 animate-pulse'
                            }`} />
                            <div className={`flex-1 p-3 rounded-xl border ${
                              isSuccess ? 'bg-emerald-500/5 border-emerald-500/15' :
                              isFailed ? 'bg-red-500/5 border-red-500/15' :
                              'bg-blue-500/5 border-blue-500/15'
                            }`}>
                              <div className="flex items-center gap-2">
                                {isSuccess ? <CheckCircle className="w-3.5 h-3.5 text-emerald-500" /> :
                                 isFailed ? <XCircle className="w-3.5 h-3.5 text-red-500" /> :
                                 <Play className="w-3.5 h-3.5 text-blue-500 animate-pulse" />}
                                <span className="text-sm font-medium text-white">Run #{run.id}</span>
                                <Badge variant={isSuccess ? 'success' : isFailed ? 'error' : 'info'} className="text-[10px]">
                                  {run.status}
                                </Badge>
                                {run.started_at && (
                                  <span className="ml-auto text-xs text-gray-400">
                                    {new Date(run.started_at * 1000).toLocaleDateString()}
                                  </span>
                                )}
                              </div>
                            </div>
                          </div>
                        )
                      })}
                    </div>
                  </Card>
                </motion.div>
              )}
            </div>
          )}
        </div>
      )}

      {/* Create Modal */}
      <Modal open={showCreate} onClose={() => setShowCreate(false)} title="New Pipeline" size="md">
        <div className="space-y-5 pt-1">
          <Input label="Name" value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. nightly-retrain" />
          <Input label="Description" value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Optional..." />
          <div>
            <label className="block text-[13px] font-semibold text-gray-300 mb-3">Template</label>
            <div className="space-y-2">
              {Object.entries(templates).map(([key, tpl]) => (
                <button
                  key={key}
                  onClick={() => setSelectedTemplate(key)}
                  className={`w-full text-left px-5 py-4 rounded-xl border-2 transition-all ${
                    selectedTemplate === key ? 'border-brand-500 bg-brand-500/10' : 'border-white/10 hover:border-white/20'
                  }`}
                >
                  <h4 className="text-sm font-semibold text-white">{tpl.name}</h4>
                  <p className="text-xs text-gray-500 mt-0.5">{tpl.description}</p>
                  <div className="flex items-center gap-1 mt-2">
                    {tpl.steps.map((s, i) => (
                      <div key={s.id} className="flex items-center gap-1">
                        <StepBadge type={s.type} />
                        {i < tpl.steps.length - 1 && <ArrowRight className="w-2 h-2 text-gray-300" />}
                      </div>
                    ))}
                  </div>
                </button>
              ))}
            </div>
          </div>
          <Button onClick={handleCreate} className="w-full" loading={createPipeline.isPending} icon={<Workflow className="w-4 h-4" />}>
            Create Pipeline
          </Button>
        </div>
      </Modal>

      {/* Confirm Delete */}
      <Modal open={!!showConfirmDelete} onClose={() => setShowConfirmDelete(null)} title="Delete Pipeline" size="sm">
        <div className="space-y-6 pt-1">
          <div className="flex items-start gap-3.5 p-4 bg-red-500/10 rounded-xl border border-red-500/20">
            <AlertTriangle className="w-5 h-5 text-red-400 shrink-0 mt-0.5" />
            <p className="text-[14px] text-red-300 leading-relaxed">
              This will permanently delete <strong>{showConfirmDelete?.name}</strong> and all its run history.
            </p>
          </div>
          <div className="flex gap-3">
            <Button variant="ghost" className="flex-1" onClick={() => setShowConfirmDelete(null)}>Cancel</Button>
            <Button variant="danger" className="flex-1" loading={deletePipeline.isPending} onClick={() => showConfirmDelete && handleDelete(showConfirmDelete)}>Delete Pipeline</Button>
          </div>
        </div>
      </Modal>
    </PageShell>
  )
}
