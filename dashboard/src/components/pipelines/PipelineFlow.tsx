import { CheckCircle, XCircle, Play, Clock, ArrowRight } from 'lucide-react'
import type { PipelineStep } from '@/api/pipelines'

const STEP_COLORS: Record<string, string> = {
  dataset:  'border-blue-400 bg-blue-500/10',
  process:  'border-violet-400 bg-violet-500/10',
  train:    'border-brand-400 bg-brand-500/10',
  evaluate: 'border-amber-400 bg-amber-500/10',
  register: 'border-emerald-400 bg-emerald-500/10',
  deploy:   'border-green-400 bg-green-500/10',
  monitor:  'border-rose-400 bg-rose-500/10',
  ab_test:  'border-indigo-400 bg-indigo-500/10',
}

const STEP_BADGES: Record<string, string> = {
  dataset:  'bg-blue-500/20 text-blue-400',
  process:  'bg-violet-500/20 text-violet-400',
  train:    'bg-brand-500/20 text-brand-400',
  evaluate: 'bg-amber-500/20 text-amber-400',
  register: 'bg-emerald-500/20 text-emerald-400',
  deploy:   'bg-green-500/20 text-green-400',
  monitor:  'bg-rose-500/20 text-rose-400',
  ab_test:  'bg-indigo-500/20 text-indigo-400',
}

interface PipelineFlowProps {
  steps: PipelineStep[]
  stepResults?: Record<string, unknown>
}

function getStepStatus(stepId: string, stepResults?: Record<string, unknown>): string {
  if (!stepResults) return 'pending'
  const result = stepResults[stepId] as Record<string, unknown> | undefined
  return (result?.status as string) || 'pending'
}

function StatusIcon({ status }: { status: string }) {
  switch (status) {
    case 'completed':
      return <CheckCircle className="w-5 h-5 text-emerald-500" />
    case 'failed':
      return <XCircle className="w-5 h-5 text-red-500" />
    case 'running':
      return <Play className="w-5 h-5 text-blue-500 animate-pulse" />
    default:
      return <Clock className="w-5 h-5 text-gray-300" />
  }
}

function stepBorder(status: string, type: string) {
  switch (status) {
    case 'completed':
      return 'border-emerald-400 bg-emerald-500/10'
    case 'failed':
      return 'border-red-400 bg-red-500/10'
    case 'running':
      return 'border-blue-400 bg-blue-500/10 ring-2 ring-blue-200 animate-pulse'
    default:
      return STEP_COLORS[type] || 'border-white/15 bg-white/[0.03]'
  }
}

export default function PipelineFlow({ steps, stepResults }: PipelineFlowProps) {
  return (
    <div className="flex items-center gap-0 overflow-x-auto py-4 px-2">
      {steps.map((step, i) => {
        const status = getStepStatus(step.id, stepResults)
        return (
          <div key={step.id} className="flex items-center shrink-0">
            {/* Step node */}
            <div
              className={`w-16 h-16 rounded-xl border-2 flex flex-col items-center justify-center gap-1 ${stepBorder(status, step.type)}`}
            >
              <StatusIcon status={status} />
              <span className="text-[9px] font-bold text-gray-400 truncate max-w-[56px]">
                {step.label}
              </span>
            </div>

            {/* Connector */}
            {i < steps.length - 1 && (
              <div className="flex items-center mx-1">
                <div className="w-6 h-0.5 bg-gray-300" />
                <ArrowRight className="w-3 h-3 text-gray-400 -ml-1" />
              </div>
            )}
          </div>
        )
      })}
    </div>
  )
}

export function StepBadge({ type }: { type: string }) {
  return (
    <span className={`text-[10px] font-semibold px-1.5 py-0.5 rounded ${STEP_BADGES[type] || 'bg-white/[0.06] text-gray-400'}`}>
      {type}
    </span>
  )
}
