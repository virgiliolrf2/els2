import { useState } from 'react'
import { ChevronDown } from 'lucide-react'
import { motion, AnimatePresence } from 'framer-motion'
import Select from '@/components/ui/Select'
import Input from '@/components/ui/Input'
import Slider from '@/components/ui/Slider'
import Tooltip from '@/components/ui/Tooltip'

export interface TrainingConfig {
  training_method: string
  lora_r: number
  lora_alpha: number
  learning_rate: string
  epochs: number
  max_steps: number
  batch_size: number
  scheduler: string
}

interface Props {
  config: TrainingConfig
  onChange: (config: TrainingConfig) => void
}

const METHODS = [
  { value: 'lora', label: 'LoRA (Recommended)' },
  { value: 'full', label: 'Full Fine-Tune' },
  { value: 'pretrain', label: 'Pre-Training' },
  { value: 'dpo', label: 'DPO' },
  { value: 'ppo', label: 'PPO' },
  { value: 'orpo', label: 'ORPO' },
]

const SCHEDULERS = [
  { value: 'cosine', label: 'Cosine' },
  { value: 'linear', label: 'Linear' },
  { value: 'constant', label: 'Constant' },
  { value: 'polynomial', label: 'Polynomial' },
]

const LEARNING_RATES = [
  { value: '1e-5', label: '1e-5 (Conservative)' },
  { value: '5e-5', label: '5e-5' },
  { value: '2e-4', label: '2e-4 (Default)' },
  { value: '5e-4', label: '5e-4 (Aggressive)' },
]

export const DEFAULT_CONFIG: TrainingConfig = {
  training_method: 'lora',
  lora_r: 16,
  lora_alpha: 32,
  learning_rate: '2e-4',
  epochs: 3,
  max_steps: 0,
  batch_size: 0,
  scheduler: 'cosine',
}

export default function AdvancedConfig({ config, onChange }: Props) {
  const [open, setOpen] = useState(false)

  const update = <K extends keyof TrainingConfig>(key: K, val: TrainingConfig[K]) =>
    onChange({ ...config, [key]: val })

  return (
    <div className="rounded-xl border border-white/10 overflow-hidden">
      <button
        onClick={() => setOpen(!open)}
        className="w-full flex items-center justify-between px-5 py-4 text-left hover:bg-white/[0.06] transition-colors"
      >
        <span className="text-sm font-medium text-gray-300">Advanced Settings</span>
        <motion.div animate={{ rotate: open ? 180 : 0 }} transition={{ duration: 0.2 }}>
          <ChevronDown className="w-4 h-4 text-gray-400" />
        </motion.div>
      </button>

      <AnimatePresence>
        {open && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: 'auto', opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.25 }}
            className="overflow-hidden"
          >
            <div className="px-5 pb-5 space-y-5 border-t border-white/[0.06] pt-5">
              {/* Training method */}
              <div>
                <label className="block text-sm font-medium text-gray-300 mb-2">Training Method</label>
                <div className="flex gap-2 flex-wrap">
                  {METHODS.map((m) => (
                    <button
                      key={m.value}
                      onClick={() => update('training_method', m.value)}
                      className={`
                        px-3 py-1.5 rounded-lg text-sm font-medium transition-colors
                        ${config.training_method === m.value
                          ? 'bg-brand-500 text-white'
                          : 'bg-white/[0.06] text-gray-400 hover:bg-white/15'
                        }
                      `}
                    >
                      {m.label}
                    </button>
                  ))}
                </div>
              </div>

              {/* Pre-training hint */}
              {config.training_method === 'pretrain' && (
                <div className="p-3 bg-amber-500/10 border border-amber-200 rounded-xl">
                  <p className="text-sm text-amber-800">
                    <strong>Pre-Training:</strong> Trains all model weights from scratch without LoRA adapters.
                    Requires more VRAM and time but produces a fully custom base model.
                  </p>
                </div>
              )}

              {/* LoRA settings (shown only for LoRA) */}
              {config.training_method === 'lora' && (
                <div className="grid grid-cols-2 gap-4">
                  <Tooltip content="Controls adapter capacity. Higher rank = more parameters but more VRAM usage. 16 is a good default." side="top">
                    <div>
                      <Slider
                        label="LoRA Rank (r)"
                        value={config.lora_r}
                        onChange={(v) => update('lora_r', v)}
                        min={4}
                        max={64}
                        step={4}
                        hint="Higher = more capacity, more VRAM"
                      />
                    </div>
                  </Tooltip>
                  <Tooltip content="Scaling factor for LoRA. Typically set to 2x the rank value." side="top">
                    <div>
                      <Slider
                        label="LoRA Alpha"
                        value={config.lora_alpha}
                        onChange={(v) => update('lora_alpha', v)}
                        min={8}
                        max={128}
                        step={8}
                        hint="Typically 2x the rank"
                      />
                    </div>
                  </Tooltip>
                </div>
              )}

              {/* Learning rate & scheduler */}
              <div className="grid grid-cols-2 gap-4">
                <Tooltip content="How fast the model learns. Lower = safer but slower convergence." side="top">
                  <div>
                    <Select
                      label="Learning Rate"
                      options={LEARNING_RATES}
                      value={config.learning_rate}
                      onChange={(e) => update('learning_rate', e.target.value)}
                    />
                  </div>
                </Tooltip>
                <Tooltip content="Controls how the learning rate changes over time during training." side="top">
                  <div>
                    <Select
                      label="Scheduler"
                      options={SCHEDULERS}
                      value={config.scheduler}
                      onChange={(e) => update('scheduler', e.target.value)}
                    />
                  </div>
                </Tooltip>
              </div>

              {/* Epochs / Steps / Batch */}
              <div className="grid grid-cols-3 gap-4">
                <Input
                  label="Epochs"
                  type="number"
                  value={config.epochs || ''}
                  onChange={(e) => update('epochs', parseInt(e.target.value) || 0)}
                  hint="0 = use max_steps. Range: 1-100"
                  min={0}
                  max={100}
                />
                <Input
                  label="Max Steps"
                  type="number"
                  value={config.max_steps || ''}
                  onChange={(e) => update('max_steps', parseInt(e.target.value) || 0)}
                  hint="0 = use epochs. Range: 0-100000"
                  min={0}
                  max={100000}
                />
                <Input
                  label="Batch Size"
                  type="number"
                  value={config.batch_size || ''}
                  onChange={(e) => update('batch_size', parseInt(e.target.value) || 0)}
                  hint="0 = auto-detect. Range: 1-256"
                  min={0}
                  max={256}
                />
              </div>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}
