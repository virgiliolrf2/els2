import { LayoutGrid, List, Trash2 } from 'lucide-react'
import SearchInput from '@/components/ui/SearchInput'
import Select from '@/components/ui/Select'
import Button from '@/components/ui/Button'
import Badge from '@/components/ui/Badge'

type ViewMode = 'grid' | 'list'

interface DatasetToolbarProps {
  searchQuery: string
  onSearchChange: (value: string) => void
  sortBy: string
  onSortChange: (value: string) => void
  formatFilter: string
  onFormatChange: (value: string) => void
  viewMode: ViewMode
  onViewModeChange: (mode: ViewMode) => void
  selectedCount: number
  onBulkDelete: () => void
}

const FORMAT_OPTIONS = [
  { value: '', label: 'All Formats' },
  { value: 'json', label: 'JSON' },
  { value: 'jsonl', label: 'JSONL' },
  { value: 'csv', label: 'CSV' },
  { value: 'parquet', label: 'Parquet' },
]

const SORT_OPTIONS = [
  { value: 'name', label: 'Name' },
  { value: 'date', label: 'Date' },
  { value: 'size', label: 'Size' },
  { value: 'rows', label: 'Rows' },
]

export default function DatasetToolbar({
  searchQuery,
  onSearchChange,
  sortBy,
  onSortChange,
  formatFilter,
  onFormatChange,
  viewMode,
  onViewModeChange,
  selectedCount,
  onBulkDelete,
}: DatasetToolbarProps) {
  return (
    <div className="flex flex-col sm:flex-row items-start sm:items-center gap-3">
      {/* Search */}
      <SearchInput
        value={searchQuery}
        onChange={onSearchChange}
        placeholder="Search datasets..."
        className="w-full sm:w-64"
      />

      {/* Filters & sort */}
      <div className="flex items-center gap-3 flex-1 min-w-0">
        <Select
          options={FORMAT_OPTIONS}
          value={formatFilter}
          onChange={(e) => onFormatChange(e.target.value)}
          className="w-36"
        />
        <Select
          options={SORT_OPTIONS}
          value={sortBy}
          onChange={(e) => onSortChange(e.target.value)}
          className="w-32"
        />

        {/* View toggle */}
        <div className="flex items-center rounded-xl border border-white/10 bg-white/5 overflow-hidden ml-auto">
          <button
            type="button"
            onClick={() => onViewModeChange('grid')}
            className={`
              p-2 transition-colors duration-200
              ${viewMode === 'grid'
                ? 'bg-brand-50 text-brand-600'
                : 'text-gray-400 hover:text-gray-300 hover:bg-white/[0.06]'
              }
            `}
            title="Grid view"
          >
            <LayoutGrid className="w-4 h-4" />
          </button>
          <button
            type="button"
            onClick={() => onViewModeChange('list')}
            className={`
              p-2 transition-colors duration-200
              ${viewMode === 'list'
                ? 'bg-brand-50 text-brand-600'
                : 'text-gray-400 hover:text-gray-300 hover:bg-white/[0.06]'
              }
            `}
            title="List view"
          >
            <List className="w-4 h-4" />
          </button>
        </div>
      </div>

      {/* Bulk actions */}
      {selectedCount > 0 && (
        <div className="flex items-center gap-2">
          <Badge variant="info" dot>
            {selectedCount} selected
          </Badge>
          <Button
            variant="danger"
            size="sm"
            icon={<Trash2 className="w-4 h-4" />}
            onClick={onBulkDelete}
          >
            Delete
          </Button>
        </div>
      )}
    </div>
  )
}
