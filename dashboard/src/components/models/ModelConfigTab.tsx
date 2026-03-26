import { useState } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import { Copy, Check, ChevronDown, ChevronRight, Code2, Settings, Cpu, Rocket } from 'lucide-react'
import Card from '@/components/ui/Card'
import Badge from '@/components/ui/Badge'
import Button from '@/components/ui/Button'
import type { RegistryModel } from '@/api/registry'

interface ModelConfigTabProps {
  model: RegistryModel
}

/** Attempt to categorize config keys into logical sections. */
function categorizeConfig(config: Record<string, unknown>): {
  training: Record<string, unknown>
  lora: Record<string, unknown>
  deployment: Record<string, unknown>
  other: Record<string, unknown>
} {
  const training: Record<string, unknown> = {}
  const lora: Record<string, unknown> = {}
  const deployment: Record<string, unknown> = {}
  const other: Record<string, unknown> = {}

  for (const [key, value] of Object.entries(config)) {
    const lower = key.toLowerCase()
    if (lower === 'deployment' && typeof value === 'object' && value !== null) {
      Object.assign(deployment, value)
    } else if (
      lower.includes('lora') ||
      lower.includes('peft') ||
      lower === 'r' ||
      lower === 'alpha' ||
      lower.includes('adapter')
    ) {
      lora[key] = value
    } else if (
      lower.includes('endpoint') ||
      lower.includes('instance') ||
      lower.includes('scaling') ||
      lower.includes('deploy')
    ) {
      deployment[key] = value
    } else if (
      lower.includes('epoch') ||
      lower.includes('batch') ||
      lower.includes('lr') ||
      lower.includes('learning_rate') ||
      lower.includes('optimizer') ||
      lower.includes('scheduler') ||
      lower.includes('warmup') ||
      lower.includes('gradient') ||
      lower.includes('weight_decay') ||
      lower.includes('max_steps') ||
      lower.includes('training') ||
      lower.includes('dataset') ||
      lower.includes('model') ||
      lower.includes('method')
    ) {
      training[key] = value
    } else {
      other[key] = value
    }
  }

  return { training, lora, deployment, other }
}

function formatConfigValue(value: unknown): React.ReactNode {
  if (value === null || value === undefined) {
    return <span className="text-gray-300">&mdash;</span>
  }
  if (typeof value === 'boolean') {
    return (
      <Badge variant={value ? 'success' : 'default'}>
        {value ? 'true' : 'false'}
      </Badge>
    )
  }
  if (typeof value === 'number') {
    if (Math.abs(value) < 0.0001 && value !== 0) return <span className="font-mono">{value.toExponential(3)}</span>
    if (Number.isInteger(value)) return <span className="font-mono">{value.toLocaleString()}</span>
    return <span className="font-mono">{value.toPrecision(6)}</span>
  }
  if (typeof value === 'string') {
    return <span className="font-mono text-brand-600">{value}</span>
  }
  if (Array.isArray(value)) {
    return (
      <span className="font-mono text-xs text-gray-600">
        [{value.join(', ')}]
      </span>
    )
  }
  if (typeof value === 'object') {
    return (
      <span className="font-mono text-xs text-gray-500">
        {JSON.stringify(value, null, 0)}
      </span>
    )
  }
  return <span className="font-mono">{String(value)}</span>
}

interface ConfigSectionProps {
  title: string
  icon: React.ReactNode
  entries: Record<string, unknown>
}

function ConfigSection({ title, icon, entries }: ConfigSectionProps) {
  const keys = Object.keys(entries)
  if (keys.length === 0) return null

  return (
    <Card padding="none">
      <div className="px-5 py-3.5 border-b border-white/[0.06] flex items-center gap-2">
        {icon}
        <h3 className="text-sm font-semibold text-gray-300">{title}</h3>
        <Badge variant="default">{keys.length}</Badge>
      </div>
      <div className="divide-y divide-white/[0.03]">
        {keys.map((key) => (
          <div
            key={key}
            className="px-5 py-3 flex items-center justify-between hover:bg-white/[0.06] transition-colors"
          >
            <span className="text-sm text-gray-400">
              {key.replace(/_/g, ' ')}
            </span>
            <div className="text-sm text-white">
              {formatConfigValue(entries[key])}
            </div>
          </div>
        ))}
      </div>
    </Card>
  )
}

export default function ModelConfigTab({ model }: ModelConfigTabProps) {
  const [copied, setCopied] = useState(false)
  const [rawExpanded, setRawExpanded] = useState(false)

  const { training, lora, deployment, other } = categorizeConfig(model.config)
  const rawJson = JSON.stringify(model.config, null, 2)

  async function handleCopyJson() {
    await navigator.clipboard.writeText(rawJson)
    setCopied(true)
    setTimeout(() => setCopied(false), 2000)
  }

  return (
    <motion.div
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.3 }}
      className="space-y-4"
    >
      {/* Copy JSON */}
      <div className="flex justify-end">
        <Button
          variant="secondary"
          size="sm"
          icon={
            copied ? (
              <Check className="w-3.5 h-3.5 text-emerald-500" />
            ) : (
              <Copy className="w-3.5 h-3.5" />
            )
          }
          onClick={handleCopyJson}
        >
          {copied ? 'Copied!' : 'Copy JSON'}
        </Button>
      </div>

      {/* Sections */}
      <ConfigSection
        title="Training Configuration"
        icon={<Settings className="w-4 h-4 text-brand-500" />}
        entries={training}
      />
      <ConfigSection
        title="LoRA Configuration"
        icon={<Cpu className="w-4 h-4 text-purple-500" />}
        entries={lora}
      />
      <ConfigSection
        title="Deployment Configuration"
        icon={<Rocket className="w-4 h-4 text-blue-500" />}
        entries={deployment}
      />
      <ConfigSection
        title="Other Configuration"
        icon={<Code2 className="w-4 h-4 text-gray-400" />}
        entries={other}
      />

      {/* Empty state */}
      {Object.keys(model.config).length === 0 && (
        <Card padding="lg">
          <div className="text-center text-gray-400 py-6">
            <Settings className="w-8 h-8 mx-auto mb-2 opacity-50" />
            <p className="text-sm">No configuration data available.</p>
          </div>
        </Card>
      )}

      {/* Raw JSON collapsible */}
      {Object.keys(model.config).length > 0 && (
        <Card padding="none">
          <button
            type="button"
            onClick={() => setRawExpanded(!rawExpanded)}
            className="w-full px-5 py-3.5 flex items-center gap-2 hover:bg-white/[0.06] transition-colors text-left"
          >
            {rawExpanded ? (
              <ChevronDown className="w-4 h-4 text-gray-400" />
            ) : (
              <ChevronRight className="w-4 h-4 text-gray-400" />
            )}
            <Code2 className="w-4 h-4 text-gray-400" />
            <span className="text-sm font-medium text-gray-600">Raw JSON</span>
          </button>
          <AnimatePresence>
            {rawExpanded && (
              <motion.div
                initial={{ height: 0, opacity: 0 }}
                animate={{ height: 'auto', opacity: 1 }}
                exit={{ height: 0, opacity: 0 }}
                transition={{ duration: 0.2 }}
                className="overflow-hidden"
              >
                <div className="px-5 pb-4">
                  <pre className="bg-gray-900 text-gray-100 rounded-xl p-4 text-xs font-mono overflow-x-auto max-h-96 overflow-y-auto">
                    {rawJson}
                  </pre>
                </div>
              </motion.div>
            )}
          </AnimatePresence>
        </Card>
      )}
    </motion.div>
  )
}
