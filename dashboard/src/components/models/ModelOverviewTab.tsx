import { useState } from 'react'
import { motion } from 'framer-motion'
import {
  Save,
  Calendar,
  FolderOpen,
  Briefcase,
  Globe,
  Server,
  Clock,
} from 'lucide-react'
import Card from '@/components/ui/Card'
import Badge from '@/components/ui/Badge'
import Button from '@/components/ui/Button'
import TagEditor from '@/components/ui/TagEditor'
import type { RegistryModel } from '@/api/registry'
import { useUpdateRegistryModel, useUpdateModelTags } from '@/api/registry'

interface ModelOverviewTabProps {
  model: RegistryModel
}

const stageBadge: Record<string, { variant: 'default' | 'success' | 'warning' | 'error' | 'info' | 'purple'; label: string }> = {
  draft: { variant: 'default', label: 'Draft' },
  staging: { variant: 'warning', label: 'Staging' },
  production: { variant: 'success', label: 'Production' },
  archived: { variant: 'error', label: 'Archived' },
}

function formatTimestamp(ts: number): string {
  return new Date(ts * 1000).toLocaleDateString('en-US', {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function formatMetricValue(value: number): string {
  if (Math.abs(value) >= 1000) return value.toLocaleString('en-US', { maximumFractionDigits: 2 })
  if (Math.abs(value) < 0.001) return value.toExponential(3)
  return value.toFixed(4)
}

export default function ModelOverviewTab({ model }: ModelOverviewTabProps) {
  const [description, setDescription] = useState(model.description)
  const [isDescriptionDirty, setIsDescriptionDirty] = useState(false)

  const updateModel = useUpdateRegistryModel()
  const updateTags = useUpdateModelTags()

  const stageInfo = stageBadge[model.stage] ?? stageBadge.draft
  const metricEntries = Object.entries(model.metrics)
  const deployment = model.config?.deployment as
    | { endpoint_name?: string; instance_type?: string; deployed_at?: number }
    | undefined

  function handleDescriptionChange(value: string) {
    setDescription(value)
    setIsDescriptionDirty(value !== model.description)
  }

  function handleSaveDescription() {
    updateModel.mutate(
      { id: model.id, description },
      { onSuccess: () => setIsDescriptionDirty(false) },
    )
  }

  function handleTagsChange(tags: string[]) {
    updateTags.mutate({ id: model.id, tags })
  }

  return (
    <motion.div
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.3 }}
      className="space-y-6"
    >
      {/* Header */}
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="text-xl font-display font-semibold text-white">
          {model.name}
        </h2>
        <Badge variant="purple">v{model.version}</Badge>
        <Badge variant={stageInfo.variant} dot>
          {stageInfo.label}
        </Badge>
      </div>

      {/* Description */}
      <Card padding="md">
        <div className="space-y-3">
          <label className="block text-sm font-medium text-gray-300">
            Description
          </label>
          <textarea
            value={description}
            onChange={(e) => handleDescriptionChange(e.target.value)}
            rows={3}
            placeholder="Describe this model..."
            className="
              w-full rounded-xl border border-white/10 bg-white/5 px-4 py-2.5 text-sm text-white
              placeholder:text-gray-400 resize-none
              focus:outline-none focus:ring-2 focus:ring-brand-500 focus:border-transparent
            "
          />
          {isDescriptionDirty && (
            <motion.div
              initial={{ opacity: 0, height: 0 }}
              animate={{ opacity: 1, height: 'auto' }}
              className="flex justify-end"
            >
              <Button
                size="sm"
                icon={<Save className="w-3.5 h-3.5" />}
                loading={updateModel.isPending}
                onClick={handleSaveDescription}
              >
                Save
              </Button>
            </motion.div>
          )}
        </div>
      </Card>

      {/* Tags */}
      <Card padding="md">
        <TagEditor
          tags={model.tags}
          onChange={handleTagsChange}
          label="Tags"
          placeholder="Add a tag..."
          suggestions={['nlp', 'vision', 'lora', 'qlora', 'classification', 'generation', 'embedding', 'fine-tuned']}
        />
      </Card>

      {/* Key Metrics */}
      {metricEntries.length > 0 && (
        <div>
          <h3 className="text-sm font-semibold text-gray-300 mb-3">
            Key Metrics
          </h3>
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-3">
            {metricEntries.map(([key, value]) => (
              <Card key={key} padding="sm" hover>
                <p className="text-xs text-gray-500 uppercase tracking-wider mb-1">
                  {key.replace(/_/g, ' ')}
                </p>
                <p className="text-lg font-semibold font-mono text-white">
                  {formatMetricValue(value)}
                </p>
              </Card>
            ))}
          </div>
        </div>
      )}

      {/* Lineage Info */}
      <Card padding="md">
        <h3 className="text-sm font-semibold text-gray-300 mb-4">
          Lineage
        </h3>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          {model.job_id && (
            <div className="flex items-start gap-3">
              <div className="p-2 bg-brand-50 rounded-lg text-brand-600">
                <Briefcase className="w-4 h-4" />
              </div>
              <div>
                <p className="text-xs text-gray-500">Training Job</p>
                <a
                  href={`/jobs/${model.job_id}`}
                  className="text-sm font-medium text-brand-600 hover:text-brand-700 underline decoration-brand-200 underline-offset-2"
                >
                  {model.job_id}
                </a>
              </div>
            </div>
          )}

          {model.model_path && (
            <div className="flex items-start gap-3">
              <div className="p-2 bg-white/[0.06] rounded-lg text-gray-500">
                <FolderOpen className="w-4 h-4" />
              </div>
              <div className="min-w-0">
                <p className="text-xs text-gray-500">Model Path</p>
                <p className="text-sm font-mono text-gray-300 truncate">
                  {model.model_path}
                </p>
              </div>
            </div>
          )}

          <div className="flex items-start gap-3">
            <div className="p-2 bg-white/[0.06] rounded-lg text-gray-500">
              <Calendar className="w-4 h-4" />
            </div>
            <div>
              <p className="text-xs text-gray-500">Created</p>
              <p className="text-sm text-gray-300">
                {formatTimestamp(model.created_at)}
              </p>
            </div>
          </div>

          <div className="flex items-start gap-3">
            <div className="p-2 bg-white/[0.06] rounded-lg text-gray-500">
              <Clock className="w-4 h-4" />
            </div>
            <div>
              <p className="text-xs text-gray-500">Last Updated</p>
              <p className="text-sm text-gray-300">
                {formatTimestamp(model.updated_at)}
              </p>
            </div>
          </div>
        </div>
      </Card>

      {/* Deployment Info */}
      {deployment && (
        <Card padding="md">
          <h3 className="text-sm font-semibold text-gray-300 mb-4 flex items-center gap-2">
            <Globe className="w-4 h-4 text-brand-500" />
            Deployment
          </h3>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
            {deployment.endpoint_name && (
              <div>
                <p className="text-xs text-gray-500">Endpoint</p>
                <p className="text-sm font-medium text-white">
                  {deployment.endpoint_name}
                </p>
              </div>
            )}
            {deployment.instance_type && (
              <div className="flex items-start gap-2">
                <Server className="w-3.5 h-3.5 text-gray-400 mt-0.5" />
                <div>
                  <p className="text-xs text-gray-500">Instance Type</p>
                  <p className="text-sm font-mono text-gray-300">
                    {deployment.instance_type}
                  </p>
                </div>
              </div>
            )}
            {deployment.deployed_at && (
              <div>
                <p className="text-xs text-gray-500">Deployed</p>
                <p className="text-sm text-gray-300">
                  {formatTimestamp(deployment.deployed_at)}
                </p>
              </div>
            )}
          </div>
        </Card>
      )}
    </motion.div>
  )
}
