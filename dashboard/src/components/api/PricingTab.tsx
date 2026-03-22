import { useState } from 'react'
import { motion } from 'framer-motion'
import { Calculator } from 'lucide-react'
import Card from '@/components/ui/Card'
import Badge from '@/components/ui/Badge'
import Spinner from '@/components/ui/Spinner'
import { staggerContainer, staggerItem } from '@/lib/motion'
import { usePricing, type PricingTier } from '@/api/api-commercial'

const tierColors: Record<string, 'default' | 'success' | 'info' | 'warning' | 'purple'> = {
  nano: 'default', small: 'success', medium: 'info', large: 'purple',
}

function TierCard({ tier }: { tier: PricingTier }) {
  return (
    <Card hover className="text-center">
      <Badge variant={tierColors[tier.key] ?? 'default'} className="mb-3">{tier.label}</Badge>
      <p className="text-caption text-text-tertiary mb-4">
        {tier.max_params_b ? `Up to ${tier.max_params_b}B params` : '70B+ params'}
      </p>
      <div className="space-y-2 mb-4">
        <div>
          <span className="text-display-sm font-display text-text-primary">${tier.input.toFixed(2)}</span>
          <span className="text-caption text-text-tertiary ml-1">/ 1M input</span>
        </div>
        <div>
          <span className="text-display-sm font-display text-text-primary">${tier.output.toFixed(2)}</span>
          <span className="text-caption text-text-tertiary ml-1">/ 1M output</span>
        </div>
      </div>
      <p className="text-micro text-text-tertiary">
        Cache hit: ${tier.cached_input.toFixed(3)}/1M
      </p>
      {tier.examples && (
        <p className="text-micro text-text-tertiary mt-2 border-t border-line-DEFAULT pt-2">{tier.examples}</p>
      )}
    </Card>
  )
}

export default function PricingTab() {
  const { data: pricing, isLoading } = usePricing()

  // Calculator state
  const [calcTier, setCalcTier] = useState('small')
  const [inputTokens, setInputTokens] = useState(10) // millions
  const [outputTokens, setOutputTokens] = useState(5)  // millions

  if (isLoading) return <div className="flex justify-center py-20"><Spinner /></div>

  const tiers = pricing?.tiers ?? []
  const discounts = pricing?.volume_discounts ?? []
  const workerShare = pricing?.worker_share ?? 0.70

  // Calculator logic
  const selectedTier = tiers.find((t) => t.key === calcTier) ?? tiers[1]
  const totalTokens = (inputTokens + outputTokens) * 1_000_000
  const baseCost = selectedTier
    ? (inputTokens * selectedTier.input + outputTokens * selectedTier.output)
    : 0
  const applicableDiscount = discounts.find((d) => totalTokens >= d.threshold_tokens)
  const discount = applicableDiscount?.discount ?? 0
  const finalCost = baseCost * (1 - discount)
  const workerEarnings = finalCost * workerShare

  return (
    <motion.div variants={staggerContainer} initial="hidden" animate="visible" className="space-y-8">
      {/* Tier cards */}
      <motion.div variants={staggerItem}>
        <h3 className="text-body-lg font-medium text-text-primary mb-4">Pricing Tiers</h3>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          {tiers.map((t) => <TierCard key={t.key} tier={t} />)}
        </div>
      </motion.div>

      {/* Volume discounts */}
      <motion.div variants={staggerItem}>
        <Card>
          <h3 className="text-body-lg font-medium text-text-primary mb-4">Volume Discounts</h3>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            {discounts.map((d) => (
              <div key={d.label} className="p-3 rounded-lg bg-surface-2 text-center">
                <p className="text-body-sm font-medium text-brand-400">{(d.discount * 100).toFixed(0)}% off</p>
                <p className="text-caption text-text-tertiary mt-1">{d.label} tokens/month</p>
              </div>
            ))}
          </div>
          <p className="text-caption text-text-tertiary mt-3">
            {(workerShare * 100).toFixed(0)}% of revenue goes directly to GPU workers
          </p>
        </Card>
      </motion.div>

      {/* Interactive calculator */}
      <motion.div variants={staggerItem}>
        <Card>
          <div className="flex items-center gap-2 mb-6">
            <Calculator size={20} className="text-brand-400" />
            <h3 className="text-body-lg font-medium text-text-primary">Cost Calculator</h3>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-8">
            {/* Controls */}
            <div className="space-y-5">
              <div>
                <label className="text-body-sm text-text-secondary mb-2 block">Model Tier</label>
                <select
                  value={calcTier}
                  onChange={(e) => setCalcTier(e.target.value)}
                  className="w-full px-3 py-2 rounded-lg bg-surface-2 border border-line-DEFAULT text-body-sm text-text-primary focus:outline-none focus:ring-2 focus:ring-brand-500/50"
                >
                  {tiers.map((t) => (
                    <option key={t.key} value={t.key}>{t.label} — ${t.input}/${t.output} per 1M</option>
                  ))}
                </select>
              </div>

              <div>
                <div className="flex justify-between mb-2">
                  <label className="text-body-sm text-text-secondary">Input Tokens (M/month)</label>
                  <span className="text-body-sm text-text-primary font-medium">{inputTokens}M</span>
                </div>
                <input
                  type="range" min={1} max={500} value={inputTokens}
                  onChange={(e) => setInputTokens(Number(e.target.value))}
                  className="w-full accent-brand-500"
                />
              </div>

              <div>
                <div className="flex justify-between mb-2">
                  <label className="text-body-sm text-text-secondary">Output Tokens (M/month)</label>
                  <span className="text-body-sm text-text-primary font-medium">{outputTokens}M</span>
                </div>
                <input
                  type="range" min={1} max={200} value={outputTokens}
                  onChange={(e) => setOutputTokens(Number(e.target.value))}
                  className="w-full accent-brand-500"
                />
              </div>
            </div>

            {/* Results */}
            <div className="space-y-4">
              <div className="p-4 rounded-xl bg-surface-2 border border-line-DEFAULT">
                <p className="text-caption text-text-tertiary">Monthly Estimate</p>
                <p className="text-display font-display text-text-primary mt-1">${finalCost.toFixed(2)}</p>
                {discount > 0 && (
                  <div className="flex items-center gap-2 mt-2">
                    <span className="text-caption text-text-tertiary line-through">${baseCost.toFixed(2)}</span>
                    <Badge variant="success">{(discount * 100).toFixed(0)}% volume discount</Badge>
                  </div>
                )}
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div className="p-3 rounded-lg bg-surface-2">
                  <p className="text-micro text-text-tertiary">Input Cost</p>
                  <p className="text-body-sm font-medium text-text-primary">
                    ${(inputTokens * (selectedTier?.input ?? 0) * (1 - discount)).toFixed(2)}
                  </p>
                </div>
                <div className="p-3 rounded-lg bg-surface-2">
                  <p className="text-micro text-text-tertiary">Output Cost</p>
                  <p className="text-body-sm font-medium text-text-primary">
                    ${(outputTokens * (selectedTier?.output ?? 0) * (1 - discount)).toFixed(2)}
                  </p>
                </div>
              </div>

              <div className="p-3 rounded-lg bg-brand-500/5 border border-brand-500/10">
                <p className="text-micro text-text-tertiary">Worker Earnings</p>
                <p className="text-body-sm font-medium text-brand-400">${workerEarnings.toFixed(2)}/month</p>
                <p className="text-micro text-text-tertiary mt-0.5">{(workerShare * 100).toFixed(0)}% of revenue</p>
              </div>
            </div>
          </div>
        </Card>
      </motion.div>
    </motion.div>
  )
}
