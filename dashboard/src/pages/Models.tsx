import { useState, useMemo } from 'react'
import { useNavigate } from 'react-router-dom'
import { Box, Sparkles, ArrowUpRight, Rocket, Archive, Plus } from 'lucide-react'
import { motion } from 'framer-motion'
import PageShell from '@/components/layout/PageShell'
import Button from '@/components/ui/Button'
import Modal from '@/components/ui/Modal'
import Input from '@/components/ui/Input'
import Spinner from '@/components/ui/Spinner'
import EmptyState from '@/components/ui/EmptyState'
import Toast from '@/components/ui/Toast'
import KanbanModelCard from '@/components/models/KanbanModelCard'
import { useToast } from '@/hooks/useToast'
import { fadeUp } from '@/utils/animations'
import { useJobs, type Job } from '@/api/jobs'
import {
  useRegistryModels, useRegisterModel, usePromoteModel,
  type RegistryModel,
} from '@/api/registry'

function timeAgo(ts: number): string {
  const s = Math.floor(Date.now() / 1000 - ts)
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.floor(s / 60)}m ago`
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`
  return `${Math.floor(s / 86400)}d ago`
}

interface KanbanItem {
  id: string
  name: string
  version?: number
  loss?: number | null
  method?: string | null
  timeAgo: string
  stage: 'draft' | 'staging' | 'production'
  registryId?: number
  jobId?: string
}

export default function Models() {
  const navigate = useNavigate()
  const { data: jobs, isLoading: jobsLoading } = useJobs()
  const { data: registryModels = [], isLoading: registryLoading } = useRegistryModels()
  const registerModel = useRegisterModel()
  const promoteModel = usePromoteModel()
  const { toast, showSuccess, showError } = useToast()

  const [showRegister, setShowRegister] = useState(false)
  const [registerName, setRegisterName] = useState('')
  const [registerDesc, setRegisterDesc] = useState('')
  const [registerJobId, setRegisterJobId] = useState('')

  const isLoading = jobsLoading || registryLoading

  // Build kanban items: merge completed jobs with registry models
  const kanbanItems = useMemo(() => {
    const items: KanbanItem[] = []
    const registryJobIds = new Set(registryModels.map((m) => m.job_id).filter(Boolean))

    // Registry models
    registryModels.forEach((m) => {
      if (m.stage === 'archived') return
      items.push({
        id: `reg-${m.id}`,
        name: m.name,
        version: m.version,
        loss: m.metrics?.loss ?? null,
        method: null,
        timeAgo: timeAgo(m.created_at),
        stage: m.stage === 'production' ? 'production' : m.stage === 'staging' ? 'staging' : 'draft',
        registryId: m.id,
        jobId: m.job_id,
      })
    })

    // Completed jobs without registry entry = draft
    const completedJobs = (jobs ?? []).filter((j) => j.status === 'COMPLETED')
    completedJobs.forEach((j) => {
      if (registryJobIds.has(j.job_id)) return
      items.push({
        id: `job-${j.job_id}`,
        name: j.model.split('/').pop() || j.model,
        loss: j.current_loss,
        method: j.training_method ?? 'lora',
        timeAgo: timeAgo(j.created_at),
        stage: 'draft',
        jobId: j.job_id,
      })
    })

    return items
  }, [jobs, registryModels])

  const columns: { stage: 'draft' | 'staging' | 'production'; label: string; dot: string; bg: string }[] = [
    { stage: 'draft', label: 'Draft', dot: 'bg-gray-400', bg: 'bg-gray-50/50' },
    { stage: 'staging', label: 'Staging', dot: 'bg-amber-400', bg: 'bg-amber-50/30' },
    { stage: 'production', label: 'Production', dot: 'bg-emerald-400', bg: 'bg-emerald-50/30' },
  ]

  const handlePromote = (item: KanbanItem) => {
    const nextStage = item.stage === 'draft' ? 'staging' : 'production'
    if (item.registryId) {
      promoteModel.mutate({ id: item.registryId, stage: nextStage }, {
        onSuccess: () => showSuccess(`Model promoted to ${nextStage}`),
        onError: (err) => showError(err.message),
      })
    } else {
      showError('Register the model first before promoting')
    }
  }

  const handleArchive = (item: KanbanItem) => {
    if (item.registryId) {
      promoteModel.mutate({ id: item.registryId, stage: 'archived' }, {
        onSuccess: () => showSuccess('Model archived'),
        onError: (err) => showError(err.message),
      })
    }
  }

  const handleRegister = () => {
    if (!registerName.trim()) return
    registerModel.mutate(
      { name: registerName, description: registerDesc, job_id: registerJobId || undefined },
      {
        onSuccess: () => {
          setShowRegister(false)
          setRegisterName('')
          setRegisterDesc('')
          setRegisterJobId('')
          showSuccess('Model registered')
        },
        onError: (err) => showError(err.message),
      },
    )
  }

  return (
    <PageShell
      title="Models"
      subtitle="Manage your trained models across lifecycle stages"
      action={
        <div className="flex gap-2">
          <Button variant="secondary" icon={<Plus className="w-4 h-4" />} onClick={() => setShowRegister(true)}>
            Register Model
          </Button>
          <Button icon={<Sparkles className="w-4 h-4" />} onClick={() => navigate('/train')}>
            Train New
          </Button>
        </div>
      }
    >
      <Toast toast={toast} />

      {isLoading ? (
        <div className="flex justify-center py-16"><Spinner size="lg" /></div>
      ) : kanbanItems.length === 0 ? (
        <EmptyState
          icon={<Box className="w-8 h-8" />}
          title="No models yet"
          description="Complete a training job or register a model to get started"
          action={{ label: 'Start Training', onClick: () => navigate('/train') }}
        />
      ) : (
        <motion.div {...fadeUp(0)} className="flex flex-col sm:flex-row gap-5 min-h-[60vh]">
          {columns.map((col) => {
            const items = kanbanItems.filter((m) => m.stage === col.stage)
            return (
              <div key={col.stage} className={`flex-1 rounded-2xl ${col.bg} border border-gray-200/60 p-4`}>
                {/* Column header */}
                <div className="flex items-center gap-2 mb-4">
                  <div className={`w-2 h-2 rounded-full ${col.dot}`} />
                  <span className="text-sm font-semibold text-gray-700">{col.label}</span>
                  <span className="text-xs text-gray-400 ml-auto">{items.length}</span>
                </div>

                {/* Cards */}
                <div className="space-y-3">
                  {items.map((item) => (
                    <KanbanModelCard
                      key={item.id}
                      name={item.name}
                      version={item.version}
                      loss={item.loss}
                      method={item.method}
                      timeAgo={item.timeAgo}
                      stage={item.stage}
                      onPromote={item.registryId ? () => handlePromote(item) : undefined}
                      onDetails={() => {
                        if (item.jobId) navigate(`/jobs/${item.jobId}`)
                      }}
                      onArchive={item.registryId ? () => handleArchive(item) : undefined}
                    />
                  ))}
                  {items.length === 0 && (
                    <p className="text-xs text-gray-400 text-center py-8">No models</p>
                  )}
                </div>
              </div>
            )
          })}
        </motion.div>
      )}

      {/* Register Modal */}
      <Modal open={showRegister} onClose={() => setShowRegister(false)} title="Register Model" size="sm">
        <div className="space-y-5 pt-1">
          <Input label="Model Name" value={registerName} onChange={(e) => setRegisterName(e.target.value)} placeholder="e.g. llama-7b-finetuned" />
          <Input label="Description" value={registerDesc} onChange={(e) => setRegisterDesc(e.target.value)} placeholder="Optional..." />
          <Input label="From Job ID" value={registerJobId} onChange={(e) => setRegisterJobId(e.target.value)} placeholder="Link to training job (optional)" />
          <Button onClick={handleRegister} className="w-full" loading={registerModel.isPending} icon={<Plus className="w-4 h-4" />}>
            Register
          </Button>
        </div>
      </Modal>
    </PageShell>
  )
}
