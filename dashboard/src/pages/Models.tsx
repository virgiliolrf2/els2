import { useState, useMemo, useCallback } from 'react'
import { useNavigate } from 'react-router-dom'
import { Box, Sparkles, Plus, FlaskConical, Upload, Trash2 } from 'lucide-react'
import { motion } from 'framer-motion'
import PageShell from '@/components/layout/PageShell'
import Button from '@/components/ui/Button'
import Modal from '@/components/ui/Modal'
import ConfirmDialog from '@/components/ui/ConfirmDialog'
import Input from '@/components/ui/Input'
import { SkeletonGrid } from '@/components/ui/Skeleton'
import QueryErrorState from '@/components/ui/QueryErrorState'
import EmptyState from '@/components/ui/EmptyState'
import Badge from '@/components/ui/Badge'
import Card from '@/components/ui/Card'
import ModelToolbar from '@/components/models/ModelToolbar'
import DraggableKanban, { type KanbanItem } from '@/components/models/DraggableKanban'
import ModelCompareModal from '@/components/models/ModelCompareModal'
import ModelDeployModal from '@/components/models/ModelDeployModal'
import { useToast } from '@/hooks/useToast'
import { fadeUp } from '@/utils/animations'
import { useJobs } from '@/api/jobs'
import {
  useRegistryModels,
  useRegisterModel,
  usePromoteModel,
  useDeleteRegistryModel,
  type RegistryModel,
} from '@/api/registry'
import ModelImportModal from '@/components/models/ModelImportModal'

function timeAgo(ts: number): string {
  const s = Math.floor(Date.now() / 1000 - ts)
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.floor(s / 60)}m ago`
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`
  return `${Math.floor(s / 86400)}d ago`
}

type ViewMode = 'kanban' | 'list' | 'grid'

const STAGE_VARIANTS: Record<string, 'default' | 'success' | 'warning' | 'info' | 'purple'> = {
  draft: 'default',
  staging: 'warning',
  production: 'success',
  archived: 'info',
}

export default function Models() {
  const navigate = useNavigate()
  const { data: jobs, isLoading: jobsLoading, isError: jobsError, error: jobsErr, refetch: refetchJobs } = useJobs()
  const { data: registryModels = [], isLoading: registryLoading, isError: regError, error: regErr, refetch: refetchReg } = useRegistryModels()
  const registerModel = useRegisterModel()
  const promoteModel = usePromoteModel()
  const deleteModel = useDeleteRegistryModel()
  const { showSuccess, showError } = useToast()

  // UI state
  const [searchQuery, setSearchQuery] = useState('')
  const [stageFilter, setStageFilter] = useState('')
  const [viewMode, setViewMode] = useState<ViewMode>('kanban')
  const [selectedIds, setSelectedIds] = useState<number[]>([])
  const [showRegister, setShowRegister] = useState(false)
  const [showCompare, setShowCompare] = useState(false)
  const [deployModel, setDeployModel] = useState<RegistryModel | null>(null)
  const [registerName, setRegisterName] = useState('')
  const [registerDesc, setRegisterDesc] = useState('')
  const [registerJobId, setRegisterJobId] = useState('')
  const [confirmArchive, setConfirmArchive] = useState<string | null>(null)
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null)
  const [showImport, setShowImport] = useState(false)

  const isLoading = jobsLoading || registryLoading

  // Build kanban items
  const kanbanItems = useMemo(() => {
    const items: KanbanItem[] = []
    const registryJobIds = new Set(registryModels.map((m) => m.job_id).filter(Boolean))

    registryModels.forEach((m) => {
      if (m.stage === 'archived' && stageFilter !== 'archived') return
      items.push({
        id: `reg-${m.id}`,
        name: m.name,
        version: m.version,
        loss: m.metrics?.loss ?? null,
        method: (m.config?.training_method as string) ?? null,
        timeAgo: timeAgo(m.created_at),
        stage: m.stage === 'production' ? 'production' : m.stage === 'staging' ? 'staging' : 'draft',
        registryId: m.id,
        jobId: m.job_id,
        tags: m.tags,
      })
    })

    const completedJobs = (jobs ?? []).filter((j) => j.status === 'COMPLETED')
    completedJobs.forEach((j) => {
      if (registryJobIds.has(j.job_id)) return
      items.push({
        id: `job-${j.job_id}`,
        name: (j.model ?? '').split('/').pop() || j.model || 'Unknown',
        loss: j.current_loss,
        method: j.training_method ?? 'lora',
        timeAgo: timeAgo(j.created_at),
        stage: 'draft',
        jobId: j.job_id,
      })
    })

    return items
  }, [jobs, registryModels, stageFilter])

  // Filter items
  const filteredItems = useMemo(() => {
    let items = kanbanItems
    if (searchQuery) {
      const q = searchQuery.toLowerCase()
      items = items.filter((m) => m.name.toLowerCase().includes(q))
    }
    if (stageFilter && stageFilter !== 'all') {
      items = items.filter((m) => m.stage === stageFilter)
    }
    return items
  }, [kanbanItems, searchQuery, stageFilter])

  const columns: { stage: 'draft' | 'staging' | 'production'; label: string; dot: string; bg: string }[] = [
    { stage: 'draft', label: 'Draft', dot: 'bg-gray-400', bg: 'bg-gray-50/50' },
    { stage: 'staging', label: 'Staging', dot: 'bg-amber-400', bg: 'bg-amber-50/30' },
    { stage: 'production', label: 'Production', dot: 'bg-emerald-400', bg: 'bg-emerald-50/30' },
  ]

  const findItem = useCallback(
    (itemId: string) => kanbanItems.find((i) => i.id === itemId),
    [kanbanItems],
  )

  const handlePromote = useCallback(
    (itemId: string) => {
      const item = findItem(itemId)
      if (!item) return
      const nextStage = item.stage === 'draft' ? 'staging' : 'production'
      if (item.registryId) {
        promoteModel.mutate(
          { id: item.registryId, stage: nextStage },
          {
            onSuccess: () => showSuccess(`Model promoted to ${nextStage}`),
            onError: (err) => showError(err.message),
          },
        )
      } else {
        showError('Register the model first before promoting')
      }
    },
    [findItem, promoteModel, showSuccess, showError],
  )

  const handleArchive = useCallback(
    (itemId: string) => {
      setConfirmArchive(itemId)
    },
    [],
  )

  const executeArchive = useCallback(() => {
    if (!confirmArchive) return
    const item = findItem(confirmArchive)
    if (!item?.registryId) return
    promoteModel.mutate(
      { id: item.registryId, stage: 'archived' },
      {
        onSuccess: () => { showSuccess('Model archived'); setConfirmArchive(null) },
        onError: (err) => { showError(err.message); setConfirmArchive(null) },
      },
    )
  }, [confirmArchive, findItem, promoteModel, showSuccess, showError])

  const handleDelete = useCallback(
    (itemId: string) => {
      const item = findItem(itemId)
      if (!item) return
      if (!item.registryId) {
        showError('Only registered models can be deleted from the registry')
        return
      }
      setConfirmDelete(itemId)
    },
    [findItem, showError],
  )

  const executeDelete = useCallback(() => {
    if (!confirmDelete) return
    const item = findItem(confirmDelete)
    if (!item?.registryId) return
    deleteModel.mutate(item.registryId, {
      onSuccess: () => { showSuccess('Model deleted'); setConfirmDelete(null) },
      onError: (err) => { showError(err.message); setConfirmDelete(null) },
    })
  }, [confirmDelete, findItem, deleteModel, showSuccess, showError])

  const handleDrop = useCallback(
    (itemId: string, newStage: string) => {
      const item = findItem(itemId)
      if (!item?.registryId) {
        showError('Register the model first to change its stage')
        return
      }
      promoteModel.mutate(
        { id: item.registryId, stage: newStage },
        {
          onSuccess: () => showSuccess(`Model moved to ${newStage}`),
          onError: (err) => showError(err.message),
        },
      )
    },
    [findItem, promoteModel, showSuccess, showError],
  )

  const handleDetails = useCallback(
    (itemId: string) => {
      const item = findItem(itemId)
      if (!item) return
      if (item.registryId) {
        navigate(`/models/${item.registryId}`)
      } else if (item.jobId) {
        navigate(`/jobs/${item.jobId}`)
      }
    },
    [findItem, navigate],
  )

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

  const toggleSelect = (id: number) => {
    setSelectedIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id],
    )
  }

  return (
    <PageShell
      title="Models Workshop"
      subtitle="Register, test, deploy, and manage your trained models"
      action={
        <div className="flex gap-2">
          <Button variant="ghost" icon={<FlaskConical className="w-4 h-4" />} onClick={() => navigate('/models/playground')}>
            Test Studio
          </Button>
          <Button variant="secondary" icon={<Upload className="w-4 h-4" />} onClick={() => setShowImport(true)}>
            Import Model
          </Button>
          <Button variant="secondary" icon={<Plus className="w-4 h-4" />} onClick={() => setShowRegister(true)}>
            Register Model
          </Button>
          <Button icon={<Sparkles className="w-4 h-4" />} onClick={() => navigate('/train')}>
            Train New
          </Button>
        </div>
      }
    >
      {/* Stage Count Strip — Forge Identity */}
      {!isLoading && kanbanItems.length > 0 && (
        <motion.div {...fadeUp(0)} className="mb-5">
          <div className="flex items-center gap-3 px-5 py-3 rounded-xl bg-gradient-to-r from-emerald-50/80 via-white to-emerald-50/80 border border-emerald-200/30">
            <Box className="w-4 h-4 text-emerald-500" />
            <div className="flex items-center gap-4 text-sm">
              {columns.map((col) => {
                const count = kanbanItems.filter((i) => i.stage === col.stage).length
                return (
                  <span key={col.stage} className="flex items-center gap-1.5">
                    <span className={`w-2 h-2 rounded-full ${col.dot}`} />
                    <span className="font-display font-bold text-gray-900">{count}</span>
                    <span className="text-gray-500">{col.label}</span>
                  </span>
                )
              })}
              {(() => {
                const archivedCount = registryModels.filter((m) => m.stage === 'archived').length
                return archivedCount > 0 ? (
                  <span className="flex items-center gap-1.5 text-gray-400">
                    <span className="w-2 h-2 rounded-full bg-gray-300" />
                    <span className="font-display font-bold">{archivedCount}</span>
                    Archived
                  </span>
                ) : null
              })()}
            </div>
            <span className="ml-auto text-xs text-gray-400 font-mono">{kanbanItems.length} total</span>
          </div>
        </motion.div>
      )}

      {/* Toolbar */}
      <ModelToolbar
        searchQuery={searchQuery}
        onSearchChange={setSearchQuery}
        stageFilter={stageFilter}
        onStageChange={setStageFilter}
        viewMode={viewMode}
        onViewModeChange={(v) => setViewMode(v as ViewMode)}
        selectedIds={selectedIds}
        onCompare={() => setShowCompare(true)}
        onRegister={() => setShowRegister(true)}
      />

      {jobsError || regError ? (
        <QueryErrorState error={jobsErr || regErr} onRetry={() => { refetchJobs(); refetchReg() }} />
      ) : isLoading ? (
        <SkeletonGrid count={6} />
      ) : filteredItems.length === 0 ? (
        <EmptyState
          icon={<Box className="w-8 h-8" />}
          title={searchQuery || stageFilter ? 'No matching models' : 'No models yet'}
          description={
            searchQuery || stageFilter
              ? 'Try adjusting your search or filters'
              : 'Complete a training job or register a model to get started'
          }
          action={
            !searchQuery && !stageFilter
              ? { label: 'Start Training', onClick: () => navigate('/train') }
              : undefined
          }
          secondaryAction={
            searchQuery || stageFilter
              ? { label: 'Clear Filters', onClick: () => { setSearchQuery(''); setStageFilter('') } }
              : undefined
          }
        />
      ) : viewMode === 'kanban' ? (
        /* Kanban View with drag-and-drop */
        <motion.div {...fadeUp(0)}>
          <DraggableKanban
            items={filteredItems}
            columns={columns}
            onPromote={handlePromote}
            onArchive={handleArchive}
            onDetails={handleDetails}
            onDrop={handleDrop}
            onDelete={handleDelete}
          />
        </motion.div>
      ) : viewMode === 'list' ? (
        /* List View */
        <motion.div {...fadeUp(0)} className="space-y-2">
          {filteredItems.map((item, i) => {
            const regModel = item.registryId
              ? registryModels.find((m) => m.id === item.registryId)
              : undefined
            return (
              <motion.div
                key={item.id}
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ delay: i * 0.03 }}
              >
                <Card
                  padding="sm"
                  hover
                  className="flex items-center gap-4 cursor-pointer"
                  onClick={() => handleDetails(item.id)}
                >
                  <div className="flex items-center gap-3 flex-1 min-w-0">
                    {item.registryId && (
                      <input
                        type="checkbox"
                        checked={selectedIds.includes(item.registryId)}
                        onChange={(e) => {
                          e.stopPropagation()
                          toggleSelect(item.registryId!)
                        }}
                        onClick={(e) => e.stopPropagation()}
                        className="w-4 h-4 rounded border-gray-300 text-brand-500 focus:ring-brand-500"
                      />
                    )}
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="text-sm font-semibold text-gray-900 truncate">{item.name}</span>
                        {item.version && (
                          <Badge variant="purple">v{item.version}</Badge>
                        )}
                      </div>
                      <p className="text-xs text-gray-500 mt-0.5">
                        {item.method && `${item.method} · `}
                        {item.timeAgo}
                        {item.loss != null && ` · Loss: ${item.loss.toFixed(4)}`}
                      </p>
                    </div>
                  </div>
                  <div className="flex items-center gap-3">
                    {item.tags?.map((tag) => (
                      <Badge key={tag} variant="default">{tag}</Badge>
                    ))}
                    <Badge variant={STAGE_VARIANTS[item.stage] ?? 'default'} dot>
                      {item.stage}
                    </Badge>
                    {item.stage === 'draft' && item.registryId && (
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={(e) => { e.stopPropagation(); handleDelete(item.id) }}
                        icon={<Trash2 className="w-3.5 h-3.5 text-red-500" />}
                      >
                        Delete
                      </Button>
                    )}
                    {item.stage === 'production' && regModel && (
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={(e) => {
                          e.stopPropagation()
                          setDeployModel(regModel)
                        }}
                      >
                        Deploy
                      </Button>
                    )}
                  </div>
                </Card>
              </motion.div>
            )
          })}
        </motion.div>
      ) : (
        /* Grid View */
        <motion.div
          {...fadeUp(0)}
          className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4"
        >
          {filteredItems.map((item, i) => {
            const regModel = item.registryId
              ? registryModels.find((m) => m.id === item.registryId)
              : undefined
            return (
              <motion.div
                key={item.id}
                initial={{ opacity: 0, y: 12 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ delay: i * 0.04 }}
              >
                <Card hover className="cursor-pointer" onClick={() => handleDetails(item.id)}>
                  <div className="flex items-start justify-between mb-3">
                    <div className="min-w-0">
                      <p className="text-sm font-semibold text-gray-900 truncate">{item.name}</p>
                      {item.version && (
                        <span className="text-xs text-gray-500">Version {item.version}</span>
                      )}
                    </div>
                    <Badge variant={STAGE_VARIANTS[item.stage] ?? 'default'} dot>
                      {item.stage}
                    </Badge>
                  </div>
                  <div className="space-y-2 text-xs text-gray-500">
                    {item.loss != null && (
                      <div className="flex justify-between">
                        <span>Loss</span>
                        <span className="font-mono text-gray-700">{item.loss.toFixed(4)}</span>
                      </div>
                    )}
                    {item.method && (
                      <div className="flex justify-between">
                        <span>Method</span>
                        <span className="text-gray-700">{item.method}</span>
                      </div>
                    )}
                    <div className="flex justify-between">
                      <span>Created</span>
                      <span className="text-gray-700">{item.timeAgo}</span>
                    </div>
                  </div>
                  {item.tags && item.tags.length > 0 && (
                    <div className="flex flex-wrap gap-1 mt-3">
                      {item.tags.slice(0, 3).map((tag) => (
                        <Badge key={tag} variant="default">{tag}</Badge>
                      ))}
                    </div>
                  )}
                  <div className="flex gap-2 mt-4">
                    <Button size="sm" variant="ghost" className="flex-1" onClick={(e) => { e.stopPropagation(); handleDetails(item.id) }}>
                      Details
                    </Button>
                    {item.stage === 'draft' && item.registryId && (
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={(e) => { e.stopPropagation(); handleDelete(item.id) }}
                        icon={<Trash2 className="w-3.5 h-3.5 text-red-500" />}
                      >
                        Delete
                      </Button>
                    )}
                    {item.stage === 'production' && regModel && (
                      <Button
                        size="sm"
                        variant="secondary"
                        className="flex-1"
                        onClick={(e) => { e.stopPropagation(); setDeployModel(regModel) }}
                      >
                        Deploy
                      </Button>
                    )}
                  </div>
                </Card>
              </motion.div>
            )
          })}
        </motion.div>
      )}

      {/* Register Modal */}
      <Modal open={showRegister} onClose={() => setShowRegister(false)} title="Register Model" size="sm">
        <div className="space-y-5 pt-1">
          <Input label="Model Name" value={registerName} onChange={(e) => setRegisterName(e.target.value)} placeholder="e.g. llama-7b-finetuned" required error={registerName.length === 0 && registerDesc.length > 0 ? 'Model name is required' : undefined} />
          <Input label="Description" value={registerDesc} onChange={(e) => setRegisterDesc(e.target.value)} placeholder="Optional..." />
          <Input label="From Job ID" value={registerJobId} onChange={(e) => setRegisterJobId(e.target.value)} placeholder="Link to training job (optional)" />
          <Button onClick={handleRegister} className="w-full" loading={registerModel.isPending} icon={<Plus className="w-4 h-4" />}>
            Register
          </Button>
        </div>
      </Modal>

      {/* Compare Modal */}
      <ModelCompareModal
        open={showCompare}
        onClose={() => { setShowCompare(false); setSelectedIds([]) }}
        modelIds={selectedIds}
      />

      {/* Confirm Archive */}
      <ConfirmDialog
        open={!!confirmArchive}
        onClose={() => setConfirmArchive(null)}
        onConfirm={executeArchive}
        title="Archive Model"
        description={`This will move the model to archived stage. You can restore it later from the archived filter.`}
        confirmLabel="Archive"
        confirmVariant="danger"
        loading={promoteModel.isPending}
      />

      {/* Confirm Delete */}
      <ConfirmDialog
        open={!!confirmDelete}
        onClose={() => setConfirmDelete(null)}
        onConfirm={executeDelete}
        title="Delete Model"
        description="This will permanently delete this model from the registry. This action cannot be undone."
        confirmLabel="Delete"
        confirmVariant="danger"
        loading={deleteModel.isPending}
        icon={<Trash2 className="w-5 h-5 text-red-500" />}
      />

      {/* Deploy Modal */}
      {deployModel && (
        <ModelDeployModal
          open={!!deployModel}
          onClose={() => setDeployModel(null)}
          model={deployModel}
        />
      )}

      {/* Import Model Modal */}
      <ModelImportModal open={showImport} onClose={() => setShowImport(false)} />
    </PageShell>
  )
}
