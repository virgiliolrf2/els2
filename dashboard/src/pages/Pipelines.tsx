import { useState } from 'react'
import {
  Workflow, Plus, Play, CheckCircle, XCircle,
  Trash2, AlertTriangle, ArrowRight, Clock,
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
import PipelineFlow, { StepBadge } from '@/components/pipelines/PipelineFlow'
import { useToast } from '@/hooks/useToast'
import { fadeScale } from '@/utils/animations'
import {
  usePipelines, usePipelineTemplates, useCreatePipeline,
  useRunPipeline, useDeletePipeline, type Pipeline,
} from '@/api/pipelines'

export default function Pipelines() {
  const { data: pipelines = [], isLoading } = usePipelines()
  const { data: templates = {} } = usePipelineTemplates()
  const createPipeline = useCreatePipeline()
  const runPipeline = useRunPipeline()
  const deletePipeline = useDeletePipeline()
  const { toast, showSuccess, showError } = useToast()

  const [showCreate, setShowCreate] = useState(false)
  const [selectedPipeline, setSelectedPipeline] = useState<Pipeline | null>(null)
  const [showConfirmDelete, setShowConfirmDelete] = useState<Pipeline | null>(null)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [selectedTemplate, setSelectedTemplate] = useState('fine-tune-deploy')

  // Auto-select first pipeline
  const activePipeline = selectedPipeline ?? (pipelines.length > 0 ? pipelines[0] : null)

  const handleCreate = () => {
    if (!name.trim()) return
    createPipeline.mutate(
      { name, description, template: selectedTemplate },
      {
        onSuccess: () => {
          setShowCreate(false)
          setName('')
          setDescription('')
          showSuccess('Pipeline created')
        },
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
      onSuccess: () => {
        setShowConfirmDelete(null)
        if (activePipeline?.id === pipeline.id) setSelectedPipeline(null)
        showSuccess('Pipeline deleted')
      },
      onError: (err) => showError(err.message),
    })
  }

  const latestRun = activePipeline?.runs?.[0]

  if (isLoading) {
    return (
      <PageShell title="ML Pipelines" subtitle="Automate your ML workflows from data to deployment.">
        <div className="flex items-center justify-center py-32"><Spinner size="lg" /></div>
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
      <Toast toast={toast} />

      {pipelines.length === 0 ? (
        <EmptyState
          icon={<Workflow className="w-7 h-7" />}
          title="No pipelines yet"
          description="Create a pipeline from a template to automate your ML workflow."
          action={{ label: 'New Pipeline', onClick: () => setShowCreate(true) }}
        />
      ) : (
        <>
          {/* Pipeline tabs */}
          <motion.div {...fadeScale(0)} className="flex items-center gap-2 mb-6 overflow-x-auto pb-1">
            {pipelines.map((p) => (
              <button
                key={p.id}
                onClick={() => setSelectedPipeline(p)}
                className={`px-4 py-2 rounded-xl text-sm font-medium transition-all whitespace-nowrap ${
                  activePipeline?.id === p.id
                    ? 'bg-brand-50 text-brand-700 border border-brand-200'
                    : 'bg-gray-100 text-gray-600 hover:bg-gray-200 border border-transparent'
                }`}
              >
                {p.name}
                <span className={`ml-2 w-1.5 h-1.5 rounded-full inline-block ${
                  p.status === 'active' ? 'bg-emerald-500' : 'bg-gray-400'
                }`} />
              </button>
            ))}
          </motion.div>

          {activePipeline && (
            <div className="space-y-6">
              {/* Visual Flow */}
              <motion.div {...fadeScale(0.05)}>
                <Card>
                  <div className="flex items-center justify-between mb-4">
                    <h3 className="text-sm font-semibold text-gray-900">Pipeline Flow</h3>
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
                        size="sm"
                        variant="danger"
                        icon={<Trash2 className="w-3.5 h-3.5" />}
                        onClick={() => setShowConfirmDelete(activePipeline)}
                      >
                        Delete
                      </Button>
                    </div>
                  </div>

                  <div className="overflow-x-auto">
                    <PipelineFlow
                      steps={activePipeline.steps}
                      stepResults={latestRun?.step_results}
                    />
                  </div>

                  {activePipeline.description && (
                    <p className="text-xs text-gray-500 mt-3">{activePipeline.description}</p>
                  )}
                </Card>
              </motion.div>

              {/* Run History */}
              {activePipeline.runs && activePipeline.runs.length > 0 && (
                <motion.div {...fadeScale(0.1)}>
                  <Card>
                    <h3 className="text-sm font-semibold text-gray-900 mb-4">Run History</h3>
                    <div className="flex items-center gap-3 overflow-x-auto pb-2">
                      {activePipeline.runs.map((run) => (
                        <div
                          key={run.id}
                          className={`shrink-0 flex items-center gap-2 px-4 py-2.5 rounded-xl border text-sm font-medium ${
                            run.status === 'completed'
                              ? 'bg-emerald-50 border-emerald-200 text-emerald-700'
                              : run.status === 'failed'
                                ? 'bg-red-50 border-red-200 text-red-700'
                                : 'bg-blue-50 border-blue-200 text-blue-700'
                          }`}
                        >
                          {run.status === 'completed' ? <CheckCircle className="w-3.5 h-3.5" /> :
                           run.status === 'failed' ? <XCircle className="w-3.5 h-3.5" /> :
                           <Play className="w-3.5 h-3.5 animate-pulse" />}
                          <span>Run #{run.id}</span>
                          {run.started_at && (
                            <span className="text-xs opacity-70">
                              {new Date(run.started_at * 1000).toLocaleDateString()}
                            </span>
                          )}
                        </div>
                      ))}
                    </div>
                  </Card>
                </motion.div>
              )}
            </div>
          )}
        </>
      )}

      {/* Create Modal */}
      <Modal open={showCreate} onClose={() => setShowCreate(false)} title="New Pipeline" size="md">
        <div className="space-y-5 pt-1">
          <Input label="Name" value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. nightly-retrain" />
          <Input label="Description" value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Optional..." />
          <div>
            <label className="block text-[13px] font-semibold text-gray-700 mb-3">Template</label>
            <div className="space-y-2">
              {Object.entries(templates).map(([key, tpl]) => (
                <button
                  key={key}
                  onClick={() => setSelectedTemplate(key)}
                  className={`w-full text-left px-5 py-4 rounded-xl border-2 transition-all ${
                    selectedTemplate === key ? 'border-brand-500 bg-brand-50' : 'border-gray-200 hover:border-gray-300'
                  }`}
                >
                  <h4 className="text-sm font-semibold text-gray-900">{tpl.name}</h4>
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

      {/* Confirm Delete Modal */}
      <Modal open={!!showConfirmDelete} onClose={() => setShowConfirmDelete(null)} title="Delete Pipeline" size="sm">
        <div className="space-y-6 pt-1">
          <div className="flex items-start gap-3.5 p-4 bg-red-50 rounded-xl border border-red-200">
            <AlertTriangle className="w-5 h-5 text-red-600 shrink-0 mt-0.5" />
            <p className="text-[14px] text-red-700 leading-relaxed">
              This will permanently delete <strong>{showConfirmDelete?.name}</strong> and all its run history.
            </p>
          </div>
          <div className="flex gap-3">
            <Button variant="ghost" className="flex-1" onClick={() => setShowConfirmDelete(null)}>
              Cancel
            </Button>
            <Button variant="danger" className="flex-1" loading={deletePipeline.isPending} onClick={() => showConfirmDelete && handleDelete(showConfirmDelete)}>
              Delete Pipeline
            </Button>
          </div>
        </div>
      </Modal>
    </PageShell>
  )
}
