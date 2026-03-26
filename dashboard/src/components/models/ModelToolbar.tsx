import { LayoutGrid, List, Columns3, GitCompareArrows, Plus } from 'lucide-react'
import { motion } from 'framer-motion'
import SearchInput from '@/components/ui/SearchInput'
import Select from '@/components/ui/Select'
import Button from '@/components/ui/Button'

type ViewMode = 'kanban' | 'list' | 'grid'

interface ModelToolbarProps {
  searchQuery: string
  onSearchChange: (value: string) => void
  stageFilter: string
  onStageChange: (stage: string) => void
  viewMode: ViewMode
  onViewModeChange: (mode: ViewMode) => void
  onCompare: () => void
  selectedIds: number[]
  onRegister: () => void
}

const stageOptions = [
  { value: '', label: 'All Stages' },
  { value: 'draft', label: 'Draft' },
  { value: 'staging', label: 'Staging' },
  { value: 'production', label: 'Production' },
  { value: 'archived', label: 'Archived' },
]

const viewModes: { mode: ViewMode; icon: React.ReactNode; label: string }[] = [
  { mode: 'kanban', icon: <Columns3 className="w-4 h-4" />, label: 'Kanban' },
  { mode: 'list', icon: <List className="w-4 h-4" />, label: 'List' },
  { mode: 'grid', icon: <LayoutGrid className="w-4 h-4" />, label: 'Grid' },
]

export default function ModelToolbar({
  searchQuery,
  onSearchChange,
  stageFilter,
  onStageChange,
  viewMode,
  onViewModeChange,
  onCompare,
  selectedIds,
  onRegister,
}: ModelToolbarProps) {
  return (
    <div className="flex flex-col sm:flex-row items-start sm:items-center gap-3">
      {/* Search */}
      <SearchInput
        value={searchQuery}
        onChange={onSearchChange}
        placeholder="Search models..."
        className="w-full sm:w-64"
      />

      {/* Stage filter */}
      <div className="w-full sm:w-44">
        <Select
          options={stageOptions}
          value={stageFilter}
          onChange={(e) => onStageChange(e.target.value)}
        />
      </div>

      {/* View mode toggle */}
      <div className="flex items-center rounded-xl border border-white/10 bg-white/5 p-0.5">
        {viewModes.map(({ mode, icon, label }) => (
          <motion.button
            key={mode}
            type="button"
            whileTap={{ scale: 0.95 }}
            onClick={() => onViewModeChange(mode)}
            title={label}
            className={`
              relative p-2 rounded-lg transition-colors duration-200
              ${viewMode === mode
                ? 'text-brand-600'
                : 'text-gray-400 hover:text-gray-300'
              }
            `}
          >
            {viewMode === mode && (
              <motion.div
                layoutId="viewModeHighlight"
                className="absolute inset-0 bg-brand-500/10 rounded-lg border border-brand-200/40"
                transition={{ type: 'spring', stiffness: 400, damping: 30 }}
              />
            )}
            <span className="relative z-10">{icon}</span>
          </motion.button>
        ))}
      </div>

      {/* Spacer */}
      <div className="flex-1 hidden sm:block" />

      {/* Compare button */}
      <Button
        variant="secondary"
        size="md"
        icon={<GitCompareArrows className="w-4 h-4" />}
        disabled={selectedIds.length < 2}
        onClick={onCompare}
      >
        Compare{selectedIds.length >= 2 ? ` (${selectedIds.length})` : ''}
      </Button>

      {/* Register button */}
      <Button
        variant="secondary"
        size="md"
        icon={<Plus className="w-4 h-4" />}
        onClick={onRegister}
      >
        Register
      </Button>
    </div>
  )
}
