import { useState, useEffect } from 'react'
import { useNavigate } from 'react-router-dom'
import { motion, AnimatePresence } from 'framer-motion'
import { Box, Database, Rocket, Check, AlertTriangle } from 'lucide-react'
import PageShell from '@/components/layout/PageShell'
import Card from '@/components/ui/Card'
import Button from '@/components/ui/Button'
import ModelPicker from '@/components/training/ModelPicker'
import DatasetPicker from '@/components/training/DatasetPicker'
import AdvancedConfig, { DEFAULT_CONFIG, type TrainingConfig } from '@/components/training/AdvancedConfig'
import CostPreview from '@/components/training/CostPreview'
import TrainButton from '@/components/training/TrainButton'
import { useCreateJob, useEstimateCost } from '@/api/jobs'

const STEPS = [
  { key: 'model', label: 'Choose Model', icon: Box },
  { key: 'dataset', label: 'Choose Dataset', icon: Database },
  { key: 'train', label: 'Review & Train', icon: Rocket },
]

export default function Train() {
  const [step, setStep] = useState(0)
  const [model, setModel] = useState('')
  const [dataset, setDataset] = useState('')
  const [config, setConfig] = useState<TrainingConfig>(DEFAULT_CONFIG)

  const navigate = useNavigate()
  const createJob = useCreateJob()
  const estimate = useEstimateCost()

  // Auto-estimate when reaching step 3 or config changes on that step
  useEffect(() => {
    if (step === 2 && model && dataset) {
      estimate.mutate({
        model_id: model,
        dataset,
        training_method: config.training_method,
        epochs: config.epochs || undefined,
        max_steps: config.max_steps || undefined,
        batch_size: config.batch_size || undefined,
        learning_rate: parseFloat(config.learning_rate),
        lora_r: config.lora_r,
      })
    }
  }, [step, model, dataset, config.training_method, config.epochs, config.max_steps, config.batch_size, config.learning_rate, config.lora_r]) // eslint-disable-line react-hooks/exhaustive-deps

  const canNext = step === 0 ? !!model : step === 1 ? !!dataset : true

  const handleTrain = async () => {
    try {
      const result = await createJob.mutateAsync({
        model_id: model,
        dataset,
        training_method: config.training_method,
        epochs: config.epochs || undefined,
        max_steps: config.max_steps || undefined,
        batch_size: config.batch_size || undefined,
        learning_rate: parseFloat(config.learning_rate),
        lora_r: config.lora_r,
        lora_alpha: config.lora_alpha,
        scheduler: config.scheduler,
      })
      // Small delay for the success animation
      await new Promise((r) => setTimeout(r, 1500))
      const jobId = result.job_id ?? (result as unknown as Record<string, unknown>).id
      if (jobId) navigate(`/jobs/${jobId}`)
      else navigate('/jobs')
    } catch {
      // Error state handled by createJob.isError in the UI
    }
  }

  return (
    <PageShell
      title="Train a Model"
      subtitle="One click to fine-tune or pre-train any AI model"
    >
      {/* Stepper */}
      <div className="flex items-center justify-center gap-2 mb-8">
        {STEPS.map((s, i) => (
          <div key={s.key} className="flex items-center gap-2">
            <button
              onClick={() => {
                if (i < step) setStep(i)
              }}
              className={`
                flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-medium transition-all duration-200
                ${i === step
                  ? 'bg-brand-gradient text-white shadow-brand-sm'
                  : i < step
                  ? 'bg-brand-100 text-brand-700 cursor-pointer hover:bg-brand-200'
                  : 'bg-gray-100 text-gray-400'
                }
              `}
            >
              {i < step ? <Check className="w-4 h-4" /> : <s.icon className="w-4 h-4" />}
              <span className="hidden sm:inline">{s.label}</span>
              <span className="sm:hidden">{i + 1}</span>
            </button>
            {i < STEPS.length - 1 && (
              <div className={`w-8 h-0.5 rounded ${i < step ? 'bg-brand-gradient' : 'bg-gray-200'}`} />
            )}
          </div>
        ))}
      </div>

      {/* Step content */}
      <Card padding="lg" className="max-w-3xl mx-auto relative overflow-hidden">
        {/* Subtle gradient line at top */}
        <div className="absolute top-0 left-0 right-0 h-[2px] bg-brand-gradient" />

        <AnimatePresence mode="wait">
          {step === 0 && (
            <motion.div
              key="model"
              initial={{ opacity: 0, x: 20 }}
              animate={{ opacity: 1, x: 0 }}
              exit={{ opacity: 0, x: -20 }}
              transition={{ duration: 0.2 }}
            >
              <h2 className="text-lg font-display font-semibold text-white mb-1">Select a base model</h2>
              <p className="text-sm text-gray-500 mb-6">Browse popular models or use any model ID for fine-tuning or pre-training from scratch</p>
              <ModelPicker value={model} onChange={setModel} />
            </motion.div>
          )}

          {step === 1 && (
            <motion.div
              key="dataset"
              initial={{ opacity: 0, x: 20 }}
              animate={{ opacity: 1, x: 0 }}
              exit={{ opacity: 0, x: -20 }}
              transition={{ duration: 0.2 }}
            >
              <h2 className="text-lg font-display font-semibold text-white mb-1">Choose your dataset</h2>
              <p className="text-sm text-gray-500 mb-6">Use a HuggingFace dataset, upload your own, or pick from your library</p>
              <DatasetPicker value={dataset} onChange={setDataset} />
            </motion.div>
          )}

          {step === 2 && (
            <motion.div
              key="train"
              initial={{ opacity: 0, x: 20 }}
              animate={{ opacity: 1, x: 0 }}
              exit={{ opacity: 0, x: -20 }}
              transition={{ duration: 0.2 }}
              className="space-y-6"
            >
              <h2 className="text-lg font-display font-semibold text-white mb-1">Review & Launch</h2>

              {/* Summary */}
              <div className="grid grid-cols-2 gap-4">
                <div className="p-4 bg-gray-800/40 rounded-xl border border-gray-700/50">
                  <p className="text-xs text-gray-400 mb-1">Model</p>
                  <p className="text-sm font-semibold text-white font-mono truncate">{model}</p>
                </div>
                <div className="p-4 bg-gray-800/40 rounded-xl border border-gray-700/50">
                  <p className="text-xs text-gray-400 mb-1">Dataset</p>
                  <p className="text-sm font-semibold text-white font-mono truncate">{dataset}</p>
                </div>
              </div>

              {/* GPU compatibility */}
              <div className="flex items-center gap-3 p-4 bg-emerald-500/10 rounded-xl border border-emerald-500/20">
                <Check className="w-5 h-5 text-emerald-400 shrink-0" />
                <div>
                  <p className="text-sm font-medium text-emerald-300">Compatible with network GPUs</p>
                  <p className="text-xs text-emerald-400">{config.training_method === 'lora' ? 'LoRA — memory efficient' : 'Full precision'} training selected</p>
                </div>
              </div>

              {/* Cost estimate */}
              <CostPreview
                cost={estimate.data?.estimated_cost ?? null}
                time={estimate.data?.estimated_time ?? null}
                gpuHours={estimate.data?.gpu_hours ?? null}
                loading={estimate.isPending}
              />

              {/* Advanced settings */}
              <AdvancedConfig config={config} onChange={setConfig} />

              {/* Error */}
              {createJob.isError && (
                <div className="flex items-center gap-3 p-4 bg-red-50 rounded-xl border border-red-200/50">
                  <AlertTriangle className="w-5 h-5 text-red-500 shrink-0" />
                  <p className="text-sm text-red-700">{createJob.error?.message || 'An error occurred'}</p>
                </div>
              )}

              {/* Train button */}
              <TrainButton disabled={!model || !dataset} onClick={handleTrain} />
            </motion.div>
          )}
        </AnimatePresence>

        {/* Navigation */}
        {step < 2 && (
          <div className="flex items-center justify-between mt-8 pt-6 border-t border-gray-100">
            <Button
              variant="ghost"
              onClick={() => setStep(Math.max(0, step - 1))}
              disabled={step === 0}
            >
              Back
            </Button>
            <Button
              onClick={() => setStep(step + 1)}
              disabled={!canNext}
            >
              Continue
            </Button>
          </div>
        )}
      </Card>
    </PageShell>
  )
}
