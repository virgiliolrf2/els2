import { useState, useRef } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import {
  ChevronUp, ChevronDown, ChevronLeft, ChevronRight,
  ChevronsLeft, ChevronsRight,
} from 'lucide-react'
import SearchInput from '@/components/ui/SearchInput'
import Select from '@/components/ui/Select'
import Badge from '@/components/ui/Badge'
import Spinner from '@/components/ui/Spinner'
import { useDatasetPreviewPaginated } from '@/api/datasets'

interface DataTableProps {
  filename: string
}

const PAGE_SIZE_OPTIONS = [
  { value: '10', label: '10 rows' },
  { value: '25', label: '25 rows' },
  { value: '50', label: '50 rows' },
  { value: '100', label: '100 rows' },
]

function CellTooltip({ content }: { content: string }) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLTableCellElement>(null)
  const truncated = content && content.length > 80

  return (
    <td
      ref={ref}
      className="py-2.5 px-3 text-sm text-gray-300 max-w-[240px] truncate relative cursor-default"
      onMouseEnter={() => truncated && setOpen(true)}
      onMouseLeave={() => setOpen(false)}
      title={truncated ? content : undefined}
    >
      {content ?? ''}
      <AnimatePresence>
        {open && truncated && (
          <motion.div
            initial={{ opacity: 0, y: 4 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: 4 }}
            transition={{ duration: 0.12 }}
            className="absolute z-30 left-0 top-full mt-1 max-w-sm p-3 rounded-xl bg-gray-900 text-white text-xs shadow-lg whitespace-pre-wrap break-words"
          >
            {content}
          </motion.div>
        )}
      </AnimatePresence>
    </td>
  )
}

export default function DataTable({ filename }: DataTableProps) {
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(25)
  const [sortCol, setSortCol] = useState('')
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('asc')
  const [search, setSearch] = useState('')

  const { data, isLoading, isFetching } = useDatasetPreviewPaginated(filename, {
    page,
    page_size: pageSize,
    sort_col: sortCol || undefined,
    sort_dir: sortCol ? sortDir : undefined,
    search: search || undefined,
  })

  function handleSort(col: string) {
    if (sortCol === col) {
      setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'))
    } else {
      setSortCol(col)
      setSortDir('asc')
    }
    setPage(1)
  }

  function handlePageSizeChange(newSize: string) {
    setPageSize(Number(newSize))
    setPage(1)
  }

  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-16">
        <Spinner size="lg" />
      </div>
    )
  }

  if (!data || data.columns.length === 0) {
    return (
      <div className="text-center py-16 text-sm text-gray-500">
        No data available for preview.
      </div>
    )
  }

  const totalPages = data.total_pages || 1

  return (
    <div className="space-y-4">
      {/* Toolbar */}
      <div className="flex items-center gap-3">
        <SearchInput
          value={search}
          onChange={(v) => { setSearch(v); setPage(1) }}
          placeholder="Filter rows..."
          className="w-64"
        />
        <div className="flex-1" />
        {isFetching && (
          <Spinner size="sm" />
        )}
        <span className="text-xs text-gray-500">
          {data.total_rows.toLocaleString()} total rows
        </span>
      </div>

      {/* Table */}
      <div className="overflow-x-auto rounded-xl border border-white/10">
        <table className="w-full text-sm">
          <thead>
            <tr className="bg-white/[0.03] border-b border-white/10">
              {data.columns.map((col) => (
                <th
                  key={col}
                  className="text-left py-2.5 px-3 text-xs font-medium text-gray-500 uppercase tracking-wider cursor-pointer select-none hover:text-gray-300 transition-colors"
                  onClick={() => handleSort(col)}
                >
                  <div className="flex items-center gap-1">
                    <span className="truncate">{col}</span>
                    <div className="flex flex-col -space-y-1 shrink-0">
                      <ChevronUp
                        className={`w-3 h-3 ${
                          sortCol === col && sortDir === 'asc'
                            ? 'text-brand-500'
                            : 'text-gray-300'
                        }`}
                      />
                      <ChevronDown
                        className={`w-3 h-3 ${
                          sortCol === col && sortDir === 'desc'
                            ? 'text-brand-500'
                            : 'text-gray-300'
                        }`}
                      />
                    </div>
                  </div>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {data.rows.map((row, i) => (
              <tr
                key={i}
                className={`
                  border-b border-white/[0.03] transition-colors
                  ${i % 2 === 0 ? 'bg-transparent' : 'bg-white/[0.02]'}
                  hover:bg-brand-500/5
                `}
              >
                {data.columns.map((col) => (
                  <CellTooltip key={col} content={row[col] ?? ''} />
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* Pagination */}
      <div className="flex items-center justify-between">
        <Select
          options={PAGE_SIZE_OPTIONS}
          value={String(pageSize)}
          onChange={(e) => handlePageSizeChange(e.target.value)}
          className="w-32"
        />

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setPage(1)}
            disabled={page <= 1}
            className="p-1.5 rounded-lg text-gray-400 hover:text-gray-300 hover:bg-white/10 disabled:opacity-40 disabled:pointer-events-none transition-colors"
            title="First page"
          >
            <ChevronsLeft className="w-4 h-4" />
          </button>
          <button
            type="button"
            onClick={() => setPage((p) => Math.max(1, p - 1))}
            disabled={page <= 1}
            className="p-1.5 rounded-lg text-gray-400 hover:text-gray-300 hover:bg-white/10 disabled:opacity-40 disabled:pointer-events-none transition-colors"
            title="Previous page"
          >
            <ChevronLeft className="w-4 h-4" />
          </button>

          <span className="text-sm text-gray-400 px-2">
            Page <span className="font-medium text-white">{page}</span> of{' '}
            <span className="font-medium text-white">{totalPages}</span>
          </span>

          <button
            type="button"
            onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
            disabled={page >= totalPages}
            className="p-1.5 rounded-lg text-gray-400 hover:text-gray-300 hover:bg-white/10 disabled:opacity-40 disabled:pointer-events-none transition-colors"
            title="Next page"
          >
            <ChevronRight className="w-4 h-4" />
          </button>
          <button
            type="button"
            onClick={() => setPage(totalPages)}
            disabled={page >= totalPages}
            className="p-1.5 rounded-lg text-gray-400 hover:text-gray-300 hover:bg-white/10 disabled:opacity-40 disabled:pointer-events-none transition-colors"
            title="Last page"
          >
            <ChevronsRight className="w-4 h-4" />
          </button>
        </div>
      </div>
    </div>
  )
}
