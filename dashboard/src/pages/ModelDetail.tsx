import { useState } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { motion, AnimatePresence } from 'framer-motion'
import {
  ArrowLeft, Rocket, Download, Copy, LayoutDashboard,
  BarChart3, Settings2, GitBranch, MessageSquare, FileText, Shield,
} from 'lucide-react'
import PageShell from '@/components/layout/PageShell'
import Button from '@/components/ui/Button'
import Badge from '@/components/ui/Badge'
import Tabs from '@/components/ui/Tabs'
import Spinner from '@/components/ui/Spinner'
import ModelOverviewTab from '@/components/models/ModelOverviewTab'
import ModelMetricsTab from '@/components/models/ModelMetricsTab'
import ModelConfigTab from '@/components/models/ModelConfigTab'
import ModelVersionsTab from '@/components/models/ModelVersionsTab'
import ModelPlaygroundTab from '@/components/models/ModelPlaygroundTab'
import ModelCardTab from '@/components/models/ModelCardTab'
import ModelDeployModal from '@/components/models/ModelDeployModal'
import { useToast } from '@/hooks/useToast'
import { useRegistryModel, useExportModel } from '@/api/registry'

const STAGE_VARIANTS: Record<string, 'default' | 'success' | 'warning' | 'info'> = {
  draft: 'default',
  staging: 'warning',
  production: 'success',
  archived: 'info',
}

const TABS = [
  { key: 'overview', label: 'Overview', icon: <LayoutDashboard className="w-4 h-4" /> },
  { key: 'metrics', label: 'Metrics', icon: <BarChart3 className="w-4 h-4" /> },
  { key: 'config', label: 'Config', icon: <Settings2 className="w-4 h-4" /> },
  { key: 'versions', label: 'Versions', icon: <GitBranch className="w-4 h-4" /> },
  { key: 'playground', label: 'Playground', icon: <MessageSquare className="w-4 h-4" /> },
  { key: 'card', label: 'Model Card', icon: <FileText className="w-4 h-4" /> },
]

function timeAgo(ts: number): string {
  const s = Math.floor(Date.now() / 1000 - ts)
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.floor(s / 60)}m ago`
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`
  return `${Math.floor(s / 86400)}d ago`
}

export default function ModelDetail() {
  const { id = '' } = useParams<{ id: string }>()
  const navigate = useNavigate()
  const modelId = id ? Number(id) : 0
  const { data: model, isLoading } = useRegistryModel(modelId)
  const exportModel = useExportModel()
  const { showSuccess, showError } = useToast()

  const [activeTab, setActiveTab] = useState('overview')
  const [showDeploy, setShowDeploy] = useState(false)

  if (isLoading) {
    return (
      <PageShell title="Model Details" subtitle="Loading...">
        <div className="flex justify-center py-16">
          <Spinner size="lg" />
        </div>
      </PageShell>
    )
  }

  if (!model) {
    return (
      <PageShell title="Model Not Found" subtitle="The requested model could not be found">
        <div className="text-center py-16">
          <p className="text-sm text-gray-500 mb-4">This model may have been deleted or you may not have access.</p>
          <Button variant="secondary" onClick={() => navigate('/models')}>
            Back to Models
          </Button>
        </div>
      </PageShell>
    )
  }

  const handleExport = () => {
    exportModel.mutate(modelId, {
      onError: (err) => showError(err.message),
    })
  }

  return (
    <PageShell
      title=""
      action={
        <div className="flex gap-2">
          <Button variant="ghost" size="sm" icon={<Download className="w-4 h-4" />} onClick={handleExport} loading={exportModel.isPending}>
            Export
          </Button>
          <Button size="sm" icon={<Rocket className="w-4 h-4" />} onClick={() => setShowDeploy(true)}>
            Deploy
          </Button>
        </div>
      }
    >
      {/* Back + Header */}
      <div className="mb-6">
        <button
          onClick={() => navigate('/models')}
          className="inline-flex items-center gap-1.5 text-sm text-gray-500 hover:text-gray-700 transition-colors mb-4"
        >
          <ArrowLeft className="w-4 h-4" />
          Back to Models
        </button>

        <div className="flex items-start justify-between">
          <div>
            <div className="flex items-center gap-3">
              <h1 className="text-2xl font-semibold tracking-tight text-gray-900">{model.name}</h1>
              <Badge variant="purple">v{model.version}</Badge>
              <Badge variant={STAGE_VARIANTS[model.stage] ?? 'default'} dot>
                {model.stage}
              </Badge>
            </div>
            <p className="text-sm text-gray-500 mt-1">
              {model.description || 'No description'}
              {' · '}
              Created {timeAgo(model.created_at)}
              {model.job_id && (
                <>
                  {' · '}
                  <button
                    onClick={() => navigate(`/jobs/${model.job_id}`)}
                    className="text-brand-600 hover:text-brand-700 transition-colors"
                  >
                    View training job
                  </button>
                </>
              )}
            </p>
          </div>
        </div>
      </div>

      {/* Tabs */}
      <Tabs tabs={TABS} activeTab={activeTab} onChange={setActiveTab} className="mb-6" />

      {/* Tab content */}
      <AnimatePresence mode="wait">
        <motion.div
          key={activeTab}
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -8 }}
          transition={{ duration: 0.2 }}
        >
          {activeTab === 'overview' && <ModelOverviewTab model={model} />}
          {activeTab === 'metrics' && <ModelMetricsTab model={model} />}
          {activeTab === 'config' && <ModelConfigTab model={model} />}
          {activeTab === 'versions' && <ModelVersionsTab modelId={modelId} />}
          {activeTab === 'playground' && <ModelPlaygroundTab model={model} />}
          {activeTab === 'card' && <ModelCardTab modelId={modelId} />}
        </motion.div>
      </AnimatePresence>

      {/* Deploy Modal */}
      <ModelDeployModal
        open={showDeploy}
        onClose={() => setShowDeploy(false)}
        model={model}
      />
    </PageShell>
  )
}
