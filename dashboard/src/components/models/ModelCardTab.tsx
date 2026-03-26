import { useState } from 'react'
import { motion } from 'framer-motion'
import {
  FileText,
  Copy,
  Check,
  Target,
  Database,
  Cpu,
  SlidersHorizontal,
  BarChart3,
  AlertTriangle,
  Shield,
  Scale,
  Calendar,
  Tag,
} from 'lucide-react'
import Card from '@/components/ui/Card'
import Badge from '@/components/ui/Badge'
import Button from '@/components/ui/Button'
import Spinner from '@/components/ui/Spinner'
import { useModelCard } from '@/api/registry'

interface ModelCardTabProps {
  modelId: number
}

function formatTimestamp(ts: number): string {
  return new Date(ts * 1000).toLocaleDateString('en-US', {
    year: 'numeric',
    month: 'long',
    day: 'numeric',
  })
}

function formatMetricValue(value: number): string {
  if (Math.abs(value) >= 1000) return value.toLocaleString('en-US', { maximumFractionDigits: 2 })
  if (Math.abs(value) < 0.001) return value.toExponential(3)
  return value.toFixed(4)
}

interface SectionProps {
  title: string
  icon: React.ReactNode
  children: React.ReactNode
  delay?: number
}

function Section({ title, icon, children, delay = 0 }: SectionProps) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ delay }}
    >
      <div className="flex gap-4">
        {/* Left accent border */}
        <div className="w-1 rounded-full bg-brand-500 shrink-0" />
        <div className="flex-1 pb-6">
          <div className="flex items-center gap-2 mb-3">
            <span className="text-brand-500">{icon}</span>
            <h3 className="text-base font-display font-semibold text-white">
              {title}
            </h3>
          </div>
          {children}
        </div>
      </div>
    </motion.div>
  )
}

function generateMarkdown(card: {
  model_name: string
  version: number
  description: string
  stage: string
  created_at: number
  tags: string[]
  intended_use: string
  training_data: string
  training_method: string
  hyperparameters: Record<string, unknown>
  metrics: Record<string, number>
  limitations: string
  ethical_considerations: string
  fairness_summary?: { reports_count: number; latest_report: Record<string, unknown> }
}): string {
  const lines: string[] = [
    `# Model Card: ${card.model_name} v${card.version}`,
    '',
    `**Stage:** ${card.stage}`,
    `**Created:** ${formatTimestamp(card.created_at)}`,
    `**Tags:** ${card.tags.join(', ') || 'None'}`,
    '',
    '## Description',
    card.description || 'No description provided.',
    '',
    '## Intended Use',
    card.intended_use || 'Not specified.',
    '',
    '## Training Data',
    card.training_data || 'Not specified.',
    '',
    '## Training Method',
    card.training_method || 'Not specified.',
    '',
    '## Hyperparameters',
  ]

  const hpEntries = Object.entries(card.hyperparameters)
  if (hpEntries.length > 0) {
    lines.push('| Parameter | Value |')
    lines.push('|-----------|-------|')
    for (const [key, value] of hpEntries) {
      lines.push(`| ${key} | ${String(value)} |`)
    }
  } else {
    lines.push('No hyperparameters recorded.')
  }

  lines.push('', '## Performance Metrics')
  const metricEntries = Object.entries(card.metrics)
  if (metricEntries.length > 0) {
    lines.push('| Metric | Value |')
    lines.push('|--------|-------|')
    for (const [key, value] of metricEntries) {
      lines.push(`| ${key} | ${formatMetricValue(value)} |`)
    }
  } else {
    lines.push('No metrics recorded.')
  }

  lines.push('', '## Limitations', card.limitations || 'Not specified.')
  lines.push('', '## Ethical Considerations', card.ethical_considerations || 'Not specified.')

  if (card.fairness_summary) {
    lines.push('', '## Fairness Summary')
    lines.push(`Reports analyzed: ${card.fairness_summary.reports_count}`)
    lines.push('```json')
    lines.push(JSON.stringify(card.fairness_summary.latest_report, null, 2))
    lines.push('```')
  }

  return lines.join('\n')
}

export default function ModelCardTab({ modelId }: ModelCardTabProps) {
  const { data: card, isLoading } = useModelCard(modelId)
  const [copied, setCopied] = useState(false)

  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-20">
        <Spinner size="lg" />
      </div>
    )
  }

  if (!card) {
    return (
      <Card padding="lg">
        <div className="text-center text-gray-400 py-10">
          <FileText className="w-8 h-8 mx-auto mb-2 opacity-50" />
          <p className="text-sm">Model card could not be loaded.</p>
        </div>
      </Card>
    )
  }

  async function handleExportMarkdown() {
    if (!card) return
    const markdown = generateMarkdown(card)
    await navigator.clipboard.writeText(markdown)
    setCopied(true)
    setTimeout(() => setCopied(false), 2000)
  }

  const metricEntries = Object.entries(card.metrics)
  const hpEntries = Object.entries(card.hyperparameters)

  return (
    <motion.div
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.3 }}
    >
      {/* Document-like container */}
      <Card padding="lg" className="max-w-3xl mx-auto">
        {/* Header */}
        <div className="flex items-start justify-between mb-6">
          <div>
            <h2 className="text-2xl font-display font-bold text-white">
              {card.model_name}
            </h2>
            <div className="flex items-center gap-2 mt-2">
              <Badge variant="purple">v{card.version}</Badge>
              <Badge variant={card.stage === 'production' ? 'success' : card.stage === 'staging' ? 'warning' : 'default'} dot>
                {card.stage}
              </Badge>
            </div>
          </div>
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
            onClick={handleExportMarkdown}
          >
            {copied ? 'Copied!' : 'Export as Markdown'}
          </Button>
        </div>

        {/* Meta info */}
        <div className="flex flex-wrap items-center gap-4 text-xs text-gray-500 mb-8 pb-6 border-b border-white/[0.06]">
          <span className="flex items-center gap-1">
            <Calendar className="w-3.5 h-3.5" />
            {formatTimestamp(card.created_at)}
          </span>
          {card.tags.length > 0 && (
            <span className="flex items-center gap-1">
              <Tag className="w-3.5 h-3.5" />
              {card.tags.join(', ')}
            </span>
          )}
        </div>

        {/* Sections */}
        <div className="space-y-2">
          {/* Model Details */}
          <Section title="Model Details" icon={<FileText className="w-4 h-4" />} delay={0.05}>
            <p className="text-sm text-gray-400 leading-relaxed">
              {card.description || 'No description provided.'}
            </p>
          </Section>

          {/* Intended Use */}
          <Section title="Intended Use" icon={<Target className="w-4 h-4" />} delay={0.1}>
            <p className="text-sm text-gray-400 leading-relaxed">
              {card.intended_use || 'Not specified.'}
            </p>
          </Section>

          {/* Training Data */}
          <Section title="Training Data" icon={<Database className="w-4 h-4" />} delay={0.15}>
            <p className="text-sm text-gray-400 leading-relaxed">
              {card.training_data || 'Not specified.'}
            </p>
          </Section>

          {/* Training Method */}
          <Section title="Training Method" icon={<Cpu className="w-4 h-4" />} delay={0.2}>
            <p className="text-sm text-gray-400 leading-relaxed">
              {card.training_method || 'Not specified.'}
            </p>
          </Section>

          {/* Hyperparameters */}
          <Section title="Hyperparameters" icon={<SlidersHorizontal className="w-4 h-4" />} delay={0.25}>
            {hpEntries.length > 0 ? (
              <div className="grid grid-cols-2 gap-x-8 gap-y-2">
                {hpEntries.map(([key, value]) => (
                  <div key={key} className="flex items-center justify-between py-1.5 border-b border-white/[0.03]">
                    <span className="text-sm text-gray-500">{key.replace(/_/g, ' ')}</span>
                    <span className="text-sm font-mono text-white">{String(value)}</span>
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-sm text-gray-400 italic">No hyperparameters recorded.</p>
            )}
          </Section>

          {/* Performance Metrics */}
          <Section title="Performance Metrics" icon={<BarChart3 className="w-4 h-4" />} delay={0.3}>
            {metricEntries.length > 0 ? (
              <div className="overflow-hidden rounded-xl border border-white/[0.06]">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="bg-white/[0.03]">
                      <th className="text-left px-4 py-2.5 text-xs font-semibold text-gray-500 uppercase tracking-wider">
                        Metric
                      </th>
                      <th className="text-right px-4 py-2.5 text-xs font-semibold text-gray-500 uppercase tracking-wider">
                        Value
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-white/[0.03]">
                    {metricEntries.map(([key, value]) => (
                      <tr key={key} className="hover:bg-white/[0.06] transition-colors">
                        <td className="px-4 py-2.5 text-gray-400">{key.replace(/_/g, ' ')}</td>
                        <td className="px-4 py-2.5 text-right font-mono text-white">
                          {formatMetricValue(value)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="text-sm text-gray-400 italic">No metrics recorded.</p>
            )}
          </Section>

          {/* Limitations */}
          <Section title="Limitations" icon={<AlertTriangle className="w-4 h-4" />} delay={0.35}>
            <p className="text-sm text-gray-400 leading-relaxed">
              {card.limitations || 'Not specified.'}
            </p>
          </Section>

          {/* Ethical Considerations */}
          <Section title="Ethical Considerations" icon={<Shield className="w-4 h-4" />} delay={0.4}>
            <p className="text-sm text-gray-400 leading-relaxed">
              {card.ethical_considerations || 'Not specified.'}
            </p>
          </Section>

          {/* Fairness Summary */}
          {card.fairness_summary && (
            <Section title="Fairness Summary" icon={<Scale className="w-4 h-4" />} delay={0.45}>
              <div className="space-y-3">
                <p className="text-sm text-gray-600">
                  Based on <span className="font-semibold">{card.fairness_summary.reports_count}</span> fairness report{card.fairness_summary.reports_count !== 1 ? 's' : ''}.
                </p>
                <pre className="bg-gray-900 text-gray-100 rounded-xl p-4 text-xs font-mono overflow-x-auto max-h-64 overflow-y-auto">
                  {JSON.stringify(card.fairness_summary.latest_report, null, 2)}
                </pre>
              </div>
            </Section>
          )}
        </div>
      </Card>
    </motion.div>
  )
}
