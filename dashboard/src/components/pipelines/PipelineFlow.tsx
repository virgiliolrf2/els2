import { CheckCircle, XCircle, Play, Clock, ArrowRight } from 'lucide-react'
import type { PipelineStep } from '@/api/pipelines'

const STEP_COLORS: Record<string, string> = {
  dataset:  'border-blue-400 bg-blue-50',
  process:  'border-violet-400 bg-violet-50',
  train:    'border-brand-400 bg-brand-50',
  evaluate: 'border-amber-400 bg-amber-50',
  register: 'border-emerald-400 bg-emerald-50',
  deploy:   'border-green-400 bg-green-50',
  monitor:  'border-rose-400 bg-rose-50',
  ab_test:  'border-indigo-400 bg-indigo-50',
}

const STEP_BADGES: Record<string, string> = {
  dataset:  'bg-blue-100 text-blue-700',
  process:  'bg-violet-100 text-violet-700',
  train:    'bg-brand-100 text-brand-700',
  evaluate: 'bg-amber-100 text-amber-700',
  register: 'bg-emerald-100 text-emerald-700',
  deploy:   'bg-green-100 text-green-700',
  monitor:  'bg-rose-100 text-rose-700',
  ab_test:  'bg-indigo-100 text-indigo-700',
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
      return 'border-emerald-400 bg-emerald-50/50'
    case 'failed':
      return 'border-red-400 bg-red-50/50'
    case 'running':
      return 'border-blue-400 bg-blue-50/50 ring-2 ring-blue-200 animate-pulse'
    default:
      return STEP_COLORS[type] || 'border-gray-300 bg-gray-50'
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
              <span className="text-[9px] font-bold text-gray-600 truncate max-w-[56px]">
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
    <span className={`text-[10px] font-semibold px-1.5 py-0.5 rounded ${STEP_BADGES[type] || 'bg-gray-100 text-gray-600'}`}>
      {type}
    </span>
  )
}
