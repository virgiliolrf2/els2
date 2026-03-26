import { useState, useEffect } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import {
  Rocket,
  AlertTriangle,
  CheckCircle2,
  Globe,
  Server,
  DollarSign,
} from 'lucide-react'
import Modal from '@/components/ui/Modal'
import Input from '@/components/ui/Input'
import Select from '@/components/ui/Select'
import Toggle from '@/components/ui/Toggle'
import Button from '@/components/ui/Button'
import Badge from '@/components/ui/Badge'
import Card from '@/components/ui/Card'
import type { RegistryModel, DeploymentConfig } from '@/api/registry'
import { useDeployModel } from '@/api/registry'

interface ModelDeployModalProps {
  open: boolean
  onClose: () => void
  model: RegistryModel
}

const instanceTypes = [
  { value: 'gpu.small', label: 'GPU Small (T4 - 16GB)' },
  { value: 'gpu.medium', label: 'GPU Medium (A10G - 24GB)' },
  { value: 'gpu.large', label: 'GPU Large (A100 - 80GB)' },
  { value: 'cpu.xlarge', label: 'CPU XLarge (8 vCPU / 32GB)' },
]

const costPerHour: Record<string, number> = {
  'gpu.small': 0.76,
  'gpu.medium': 1.52,
  'gpu.large': 4.10,
  'cpu.xlarge': 0.34,
}

function sanitizeEndpointName(name: string): string {
  return name
    .toLowerCase()
    .replace(/[^a-z0-9-]/g, '-')
    .replace(/-+/g, '-')
    .replace(/^-|-$/g, '')
}

export default function ModelDeployModal({ open, onClose, model }: ModelDeployModalProps) {
  const deploy = useDeployModel()

  const defaultEndpoint = sanitizeEndpointName(`${model.name}-endpoint`)

  const [endpointName, setEndpointName] = useState(defaultEndpoint)
  const [instanceType, setInstanceType] = useState('gpu.small')
  const [minInstances, setMinInstances] = useState(1)
  const [maxInstances, setMaxInstances] = useState(3)
  const [autoScaling, setAutoScaling] = useState(true)
  const [deploymentResult, setDeploymentResult] = useState<DeploymentConfig | null>(null)

  // Reset state when modal opens
  useEffect(() => {
    if (open) {
      setEndpointName(defaultEndpoint)
      setInstanceType('gpu.small')
      setMinInstances(1)
      setMaxInstances(3)
      setAutoScaling(true)
      setDeploymentResult(null)
      deploy.reset()
    }
  }, [open]) // eslint-disable-line react-hooks/exhaustive-deps

  const isUnsafeStage = model.stage !== 'staging' && model.stage !== 'production'

  // Cost estimation
  const hourlyRate = costPerHour[instanceType] ?? 0
  const avgInstances = autoScaling ? (minInstances + maxInstances) / 2 : minInstances
  const estimatedMonthlyCost = hourlyRate * avgInstances * 730 // ~730 hours/month

  function handleDeploy() {
    deploy.mutate(
      {
        id: model.id,
        endpoint_name: endpointName,
        instance_type: instanceType,
        min_instances: minInstances,
        max_instances: maxInstances,
        auto_scaling: autoScaling,
      },
      {
        onSuccess: (data) => {
          setDeploymentResult(data.deployment)
        },
      },
    )
  }

  // Validate
  const minError = minInstances < 1 || minInstances > 10 ? 'Must be between 1 and 10' : undefined
  const maxError = maxInstances < 1 || maxInstances > 50
    ? 'Must be between 1 and 50'
    : maxInstances < minInstances
      ? 'Must be >= min instances'
      : undefined
  const endpointError = endpointName.length === 0 ? 'Required' : undefined

  const canDeploy =
    !endpointError &&
    !minError &&
    !maxError &&
    !deploy.isPending

  return (
    <Modal open={open} onClose={onClose} title="Deploy Model" size="lg">
      <AnimatePresence mode="wait">
        {deploymentResult ? (
          /* Success State */
          <motion.div
            key="success"
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -8 }}
            className="space-y-5"
          >
            <div className="flex flex-col items-center py-4">
              <div className="w-14 h-14 rounded-full bg-emerald-500/10 flex items-center justify-center mb-3">
                <CheckCircle2 className="w-7 h-7 text-emerald-500" />
              </div>
              <h3 className="text-lg font-semibold text-white">Deployment Created</h3>
              <p className="text-sm text-gray-400 mt-1">
                Your model is being deployed to the endpoint.
              </p>
            </div>

            <Card padding="md" className="bg-white/[0.03] border-white/[0.06]">
              <div className="grid grid-cols-2 gap-4 text-sm">
                <div>
                  <p className="text-gray-500 text-xs">Endpoint</p>
                  <p className="font-medium text-white">{deploymentResult.endpoint_name}</p>
                </div>
                <div>
                  <p className="text-gray-500 text-xs">Instance Type</p>
                  <p className="font-mono text-gray-300">{deploymentResult.instance_type}</p>
                </div>
                <div>
                  <p className="text-gray-500 text-xs">Model</p>
                  <p className="font-medium text-white">
                    {deploymentResult.model_name} v{deploymentResult.model_version}
                  </p>
                </div>
                <div>
                  <p className="text-gray-500 text-xs">Scaling</p>
                  <p className="text-gray-300">
                    {deploymentResult.min_instances} - {deploymentResult.max_instances} instances
                  </p>
                </div>
              </div>
            </Card>

            <div className="flex justify-end">
              <Button variant="secondary" onClick={onClose}>
                Close
              </Button>
            </div>
          </motion.div>
        ) : (
          /* Form State */
          <motion.div
            key="form"
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -8 }}
            className="space-y-5"
          >
            {/* Stage Warning */}
            {isUnsafeStage && (
              <motion.div
                initial={{ opacity: 0, height: 0 }}
                animate={{ opacity: 1, height: 'auto' }}
                className="flex items-start gap-3 p-3 rounded-xl bg-amber-500/10 border border-amber-200/60"
              >
                <AlertTriangle className="w-5 h-5 text-amber-500 shrink-0 mt-0.5" />
                <div>
                  <p className="text-sm font-medium text-amber-800">
                    Model is in &quot;{model.stage}&quot; stage
                  </p>
                  <p className="text-xs text-amber-600 mt-0.5">
                    It is recommended to only deploy models that are in staging or production stage.
                  </p>
                </div>
              </motion.div>
            )}

            {/* Model info */}
            <div className="flex items-center gap-3 pb-4 border-b border-white/[0.06]">
              <div className="p-2 bg-brand-500/10 rounded-lg">
                <Rocket className="w-5 h-5 text-brand-500" />
              </div>
              <div>
                <p className="text-sm font-semibold text-white">{model.name}</p>
                <div className="flex items-center gap-2 mt-0.5">
                  <Badge variant="purple">v{model.version}</Badge>
                  <Badge variant={model.stage === 'production' ? 'success' : model.stage === 'staging' ? 'warning' : 'default'}>
                    {model.stage}
                  </Badge>
                </div>
              </div>
            </div>

            {/* Endpoint Name */}
            <Input
              label="Endpoint Name"
              value={endpointName}
              onChange={(e) => setEndpointName(sanitizeEndpointName(e.target.value))}
              error={endpointError}
              icon={<Globe className="w-4 h-4" />}
              placeholder="my-model-endpoint"
            />

            {/* Instance Type */}
            <Select
              label="Instance Type"
              options={instanceTypes}
              value={instanceType}
              onChange={(e) => setInstanceType(e.target.value)}
            />

            {/* Min / Max Instances */}
            <div className="grid grid-cols-2 gap-4">
              <Input
                label="Min Instances"
                type="number"
                min={1}
                max={10}
                value={minInstances}
                onChange={(e) => setMinInstances(Math.max(1, Math.min(10, Number(e.target.value))))}
                error={minError}
                hint="1-10"
              />
              <Input
                label="Max Instances"
                type="number"
                min={1}
                max={50}
                value={maxInstances}
                onChange={(e) => setMaxInstances(Math.max(1, Math.min(50, Number(e.target.value))))}
                error={maxError}
                hint="1-50"
              />
            </div>

            {/* Auto Scaling */}
            <Toggle
              enabled={autoScaling}
              onChange={setAutoScaling}
              label="Auto Scaling"
            />

            {/* Cost Estimate */}
            <Card padding="sm" className="bg-white/[0.03] border-white/[0.06]">
              <div className="flex items-center gap-2 mb-2">
                <DollarSign className="w-4 h-4 text-gray-400" />
                <span className="text-xs font-medium text-gray-500 uppercase tracking-wider">
                  Estimated Cost
                </span>
              </div>
              <div className="flex items-baseline gap-2">
                <span className="text-2xl font-bold font-mono text-white">
                  ${estimatedMonthlyCost.toFixed(0)}
                </span>
                <span className="text-sm text-gray-500">/month</span>
              </div>
              <p className="text-xs text-gray-400 mt-1">
                Based on ${hourlyRate.toFixed(2)}/hr per instance {autoScaling ? `(avg ${avgInstances.toFixed(1)} instances)` : `(${minInstances} instance${minInstances > 1 ? 's' : ''})`}
              </p>
            </Card>

            {/* Error */}
            {deploy.isError && (
              <div className="text-sm text-red-500 bg-red-500/10 rounded-xl px-4 py-2.5 border border-red-200/50">
                {deploy.error?.message ?? 'Deployment failed. Please try again.'}
              </div>
            )}

            {/* Actions */}
            <div className="flex items-center justify-end gap-3 pt-2">
              <Button variant="ghost" onClick={onClose}>
                Cancel
              </Button>
              <Button
                icon={<Rocket className="w-4 h-4" />}
                loading={deploy.isPending}
                disabled={!canDeploy}
                onClick={handleDeploy}
              >
                Deploy
              </Button>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </Modal>
  )
}
