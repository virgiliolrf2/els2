import { useState } from 'react'
import { motion } from 'framer-motion'
import { Box, Search, Cpu } from 'lucide-react'
import Card from '@/components/ui/Card'
import Badge from '@/components/ui/Badge'
import Spinner from '@/components/ui/Spinner'
import EmptyState from '@/components/ui/EmptyState'
import { staggerContainer, staggerItem } from '@/lib/motion'
import { useModelCatalog, type CatalogModel } from '@/api/api-commercial'

const tierColors: Record<string, 'default' | 'success' | 'info' | 'warning' | 'purple'> = {
  nano: 'default',
  small: 'success',
  medium: 'info',
  large: 'purple',
}

function ModelCard({ model }: { model: CatalogModel }) {
  return (
    <Card hover>
      <div className="flex items-start justify-between mb-3">
        <div className="flex items-center gap-2 min-w-0">
          <div className="p-2 rounded-lg bg-surface-3 text-brand-400 flex-shrink-0">
            <Cpu size={18} />
          </div>
          <div className="min-w-0">
            <p className="text-body font-medium text-text-primary truncate">{model.id}</p>
            <p className="text-caption text-text-tertiary">
              {model.model_size_params > 0 ? `${model.model_size_params}B params` : model.owned_by}
            </p>
          </div>
        </div>
        <Badge variant={tierColors[model.tier] ?? 'default'}>{model.tier_label}</Badge>
      </div>

      <div className="grid grid-cols-2 gap-3 mb-3">
        <div className="p-2.5 rounded-lg bg-surface-2">
          <p className="text-micro text-text-tertiary mb-0.5">Input</p>
          <p className="text-body-sm font-medium text-text-primary">${model.input_price}/1M</p>
        </div>
        <div className="p-2.5 rounded-lg bg-surface-2">
          <p className="text-micro text-text-tertiary mb-0.5">Output</p>
          <p className="text-body-sm font-medium text-text-primary">${model.output_price}/1M</p>
        </div>
      </div>

      <div className="flex items-center justify-between text-caption text-text-tertiary">
        <span>{model.workers} worker{model.workers !== 1 ? 's' : ''}</span>
        <Badge variant={model.status === 'ready' ? 'success' : 'warning'} dot>
          {model.status}
        </Badge>
      </div>
    </Card>
  )
}

export default function ModelCatalogTab() {
  const { data: models, isLoading } = useModelCatalog()
  const [search, setSearch] = useState('')
  const [tierFilter, setTierFilter] = useState<string>('all')

  if (isLoading) return <div className="flex justify-center py-20"><Spinner /></div>

  const filtered = (models ?? []).filter((m) => {
    if (search && !m.id.toLowerCase().includes(search.toLowerCase())) return false
    if (tierFilter !== 'all' && m.tier !== tierFilter) return false
    return true
  })

  return (
    <div className="space-y-6">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center gap-3">
        <div className="relative flex-1 min-w-[200px] max-w-sm">
          <Search size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-text-tertiary" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search models..."
            className="w-full pl-9 pr-3 py-2 rounded-lg bg-surface-2 border border-line-DEFAULT text-body-sm text-text-primary placeholder:text-text-tertiary focus:outline-none focus:ring-2 focus:ring-brand-500/50"
          />
        </div>
        <select
          value={tierFilter}
          onChange={(e) => setTierFilter(e.target.value)}
          className="px-3 py-2 rounded-lg bg-surface-2 border border-line-DEFAULT text-body-sm text-text-primary focus:outline-none focus:ring-2 focus:ring-brand-500/50"
        >
          <option value="all">All Tiers</option>
          <option value="nano">Nano</option>
          <option value="small">Small</option>
          <option value="medium">Medium</option>
          <option value="large">Large</option>
        </select>
      </div>

      {/* Grid */}
      {filtered.length === 0 ? (
        <EmptyState icon={<Box size={24} />} title="No models found" description="No models match your filters, or no models are deployed to the mesh yet." />
      ) : (
        <motion.div variants={staggerContainer} initial="hidden" animate="visible" className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {filtered.map((m) => (
            <motion.div key={m.id} variants={staggerItem}>
              <ModelCard model={m} />
            </motion.div>
          ))}
        </motion.div>
      )}
    </div>
  )
}
