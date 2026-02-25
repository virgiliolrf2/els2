import { useState, useCallback, useMemo, useRef } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import {
  Database, Plus, HardDrive, FileJson, FileSpreadsheet,
  FileText, Package, Rows3, Hash,
} from 'lucide-react'
import PageShell from '@/components/layout/PageShell'
import Button from '@/components/ui/Button'
import EmptyState from '@/components/ui/EmptyState'
import { SkeletonGrid } from '@/components/ui/Skeleton'
import QueryErrorState from '@/components/ui/QueryErrorState'
import ConfirmDialog from '@/components/ui/ConfirmDialog'
import DatasetToolbar from '@/components/datasets/DatasetToolbar'
import DatasetCard from '@/components/datasets/DatasetCard'
import ImportModal from '@/components/datasets/ImportModal'
import DatasetDetailPanel from '@/components/datasets/DatasetDetailPanel'
import { useToast } from '@/hooks/useToast'
import {
  useDatasets,
  useDeleteDataset,
  useDownloadDataset,
  useDuplicateDataset,
  useBulkDeleteDatasets,
  useDatasetTags,
} from '@/api/datasets'

type ViewMode = 'grid' | 'list'
type SortBy = 'name' | 'date' | 'size' | 'rows'

const FORMAT_META: Record<string, { icon: typeof FileJson; color: string; bg: string; border: string }> = {
  json:    { icon: FileJson, color: 'text-amber-600', bg: 'bg-amber-100', border: 'border-l-amber-400' },
  jsonl:   { icon: FileJson, color: 'text-amber-600', bg: 'bg-amber-100', border: 'border-l-amber-400' },
  csv:     { icon: FileSpreadsheet, color: 'text-emerald-600', bg: 'bg-emerald-100', border: 'border-l-emerald-400' },
  tsv:     { icon: FileSpreadsheet, color: 'text-emerald-600', bg: 'bg-emerald-100', border: 'border-l-emerald-400' },
  parquet: { icon: Package, color: 'text-blue-600', bg: 'bg-blue-100', border: 'border-l-blue-400' },
  txt:     { icon: FileText, color: 'text-gray-600', bg: 'bg-gray-100', border: 'border-l-gray-400' },
}

function getFormatMeta(format: string) {
  return FORMAT_META[format?.toLowerCase()] ?? FORMAT_META.txt
}

function parseSize(s: string): number {
  const m = s.match(/([\d.]+)\s*(\w+)/)
  if (!m) return 0
  const n = parseFloat(m[1])
  const u = m[2].toLowerCase()
  if (u.startsWith('k')) return n * 1024
  if (u.startsWith('m')) return n * 1024 * 1024
  if (u.startsWith('g')) return n * 1024 * 1024 * 1024
  return n
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`
}

export default function Datasets() {
  const { data: datasets, isLoading, isError, error, refetch } = useDatasets()
  const deleteDataset = useDeleteDataset()
  const downloadDataset = useDownloadDataset()
  const duplicateDataset = useDuplicateDataset()
  const bulkDelete = useBulkDeleteDatasets()
  const { showSuccess, showError } = useToast()

  const [showImport, setShowImport] = useState(false)
  const [searchQuery, setSearchQuery] = useState('')
  const [sortBy, setSortBy] = useState<SortBy>('date')
  const [formatFilter, setFormatFilter] = useState('')
  const [viewMode, setViewMode] = useState<ViewMode>('grid')
  const [selectedFiles, setSelectedFiles] = useState<Set<string>>(new Set())
  const [openDetail, setOpenDetail] = useState('')
  const [confirmDelete, setConfirmDelete] = useState('')
  const [confirmBulkDelete, setConfirmBulkDelete] = useState(false)

  // Compute stats
  const stats = useMemo(() => {
    const list = datasets ?? []
    const totalRows = list.reduce((sum, d) => sum + (d.rows ?? 0), 0)
    const totalBytes = list.reduce((sum, d) => sum + parseSize(d.size ?? '0'), 0)
    const formats: Record<string, number> = {}
    list.forEach((d) => {
      const fmt = d.format?.toLowerCase() ?? 'unknown'
      formats[fmt] = (formats[fmt] ?? 0) + 1
    })
    return { total: list.length, totalRows, totalBytes, formats }
  }, [datasets])

  const filtered = useMemo(() => {
    let list = [...(datasets ?? [])]
    if (searchQuery) {
      const q = searchQuery.toLowerCase()
      list = list.filter((d) => d.filename.toLowerCase().includes(q))
    }
    if (formatFilter) {
      list = list.filter((d) => d.format === formatFilter)
    }
    list.sort((a, b) => {
      switch (sortBy) {
        case 'name': return a.filename.localeCompare(b.filename)
        case 'date': return (b.uploaded_at ?? '').localeCompare(a.uploaded_at ?? '')
        case 'size': return parseSize(b.size) - parseSize(a.size)
        case 'rows': return b.rows - a.rows
        default: return 0
      }
    })
    return list
  }, [datasets, searchQuery, sortBy, formatFilter])

  const toggleSelect = useCallback((filename: string) => {
    setSelectedFiles((prev) => {
      const next = new Set(prev)
      if (next.has(filename)) next.delete(filename)
      else next.add(filename)
      return next
    })
  }, [])

  const handleBulkDelete = () => {
    setConfirmBulkDelete(true)
  }

  const executeBulkDelete = () => {
    bulkDelete.mutate([...selectedFiles], {
      onSuccess: () => { showSuccess(`${selectedFiles.size} datasets deleted`); setSelectedFiles(new Set()); setConfirmBulkDelete(false) },
      onError: (err) => { showError(err.message); setConfirmBulkDelete(false) },
    })
  }

  const handleDelete = (filename: string) => {
    setConfirmDelete(filename)
  }

  const executeDelete = () => {
    if (!confirmDelete) return
    deleteDataset.mutate(confirmDelete, {
      onSuccess: () => { showSuccess('Dataset deleted'); if (openDetail === confirmDelete) setOpenDetail(''); setConfirmDelete('') },
      onError: (err) => { showError(err.message); setConfirmDelete('') },
    })
  }

  const handleDownload = (filename: string) => {
    downloadDataset.mutate(filename, { onError: (err) => showError(err.message) })
  }

  const handleDuplicate = (filename: string) => {
    duplicateDataset.mutate({ filename }, {
      onSuccess: () => showSuccess('Dataset duplicated'),
      onError: (err) => showError(err.message),
    })
  }

  return (
    <PageShell
      title="Data Vault"
      subtitle="Import, explore, transform, and manage your training data"
      action={
        <Button icon={<Plus className="w-4 h-4" />} onClick={() => setShowImport(true)}>
          Import Dataset
        </Button>
      }
    >
      {/* Storage Stats Hero — Cyan gradient bar */}
      {!isLoading && (datasets ?? []).length > 0 && (
        <motion.div
          initial={{ opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ delay: 0.05 }}
          className="mb-10"
        >
          <div className="relative overflow-hidden rounded-2xl border border-cyan-200/40">
            <div className="absolute inset-0 bg-gradient-to-r from-cyan-50 via-teal-50/60 to-cyan-50" />
            <div className="absolute top-0 right-0 w-48 h-48 bg-cyan-300/10 rounded-full blur-[60px]" />

            <div className="relative p-5">
              {/* Stats row */}
              <div className="flex items-center gap-8 mb-4">
                <div className="flex items-center gap-3">
                  <div className="w-10 h-10 rounded-xl bg-gradient-to-br from-cyan-500 to-teal-600 flex items-center justify-center shadow-lg shadow-cyan-500/20">
                    <HardDrive className="w-5 h-5 text-white" />
                  </div>
                  <div>
                    <p className="text-[10px] font-bold text-cyan-700 uppercase tracking-wider">Storage</p>
                    <p className="text-lg font-display font-bold text-gray-950">{formatBytes(stats.totalBytes)}</p>
                  </div>
                </div>

                <div className="h-8 w-px bg-cyan-200/60" />

                <div className="flex items-center gap-2">
                  <Database className="w-4 h-4 text-cyan-600" />
                  <span className="text-sm font-bold text-gray-950">
                    {stats.total} datasets
                  </span>
                </div>

                <div className="flex items-center gap-2">
                  <Rows3 className="w-4 h-4 text-cyan-600" />
                  <span className="text-sm font-bold text-gray-950">
                    {stats.totalRows.toLocaleString()} rows
                  </span>
                </div>

                {/* Format pills */}
                <div className="ml-auto flex items-center gap-2">
                  {Object.entries(stats.formats).map(([fmt, count]) => {
                    const meta = getFormatMeta(fmt)
                    return (
                      <span
                        key={fmt}
                        className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs font-semibold ${meta.bg} ${meta.color}`}
                      >
                        <meta.icon className="w-3 h-3" />
                        {fmt.toUpperCase()}: {count}
                      </span>
                    )
                  })}
                </div>
              </div>

              {/* Storage progress bar */}
              <div className="h-2 bg-white/80 rounded-full overflow-hidden shadow-inner">
                <motion.div
                  initial={{ width: 0 }}
                  animate={{ width: `${Math.min((stats.totalBytes / (10 * 1024 * 1024 * 1024)) * 100, 100)}%` }}
                  transition={{ duration: 0.8, ease: 'easeOut' }}
                  className="h-full bg-gradient-to-r from-cyan-500 to-teal-400 rounded-full"
                />
              </div>
              <div className="flex justify-between mt-1.5 text-[10px] text-cyan-700/80 font-medium">
                <span>{formatBytes(stats.totalBytes)} used</span>
                <span>10 GB quota</span>
              </div>
            </div>
          </div>
        </motion.div>
      )}

      {/* Toolbar */}
      <div className="mb-6">
      <DatasetToolbar
        searchQuery={searchQuery}
        onSearchChange={setSearchQuery}
        sortBy={sortBy}
        onSortChange={(v) => setSortBy(v as SortBy)}
        formatFilter={formatFilter}
        onFormatChange={setFormatFilter}
        viewMode={viewMode}
        onViewModeChange={(v) => setViewMode(v as ViewMode)}
        selectedCount={selectedFiles.size}
        onBulkDelete={handleBulkDelete}
      />
      </div>

      {/* Dataset list */}
      {isError ? (
        <QueryErrorState error={error} onRetry={refetch} />
      ) : isLoading ? (
        <SkeletonGrid count={6} />
      ) : !filtered.length ? (
        <EmptyState
          icon={<Database className="w-8 h-8" />}
          title={searchQuery || formatFilter ? 'No matching datasets' : 'No datasets yet'}
          description={
            searchQuery || formatFilter
              ? 'Try adjusting your search or filters'
              : 'Import a dataset to get started with your ML workshop'
          }
          action={
            !searchQuery && !formatFilter
              ? { label: 'Import Dataset', onClick: () => setShowImport(true) }
              : undefined
          }
          secondaryAction={
            searchQuery || formatFilter
              ? { label: 'Clear Filters', onClick: () => { setSearchQuery(''); setFormatFilter('') } }
              : undefined
          }
        />
      ) : (
        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          className={
            viewMode === 'grid'
              ? 'grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4'
              : 'space-y-2'
          }
        >
          {filtered.map((ds, i) => (
            <motion.div
              key={ds.filename}
              initial={{ opacity: 0, y: 12 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ delay: i * 0.03, duration: 0.2 }}
            >
              <DatasetCard
                dataset={ds}
                selected={selectedFiles.has(ds.filename)}
                onSelect={() => toggleSelect(ds.filename)}
                onOpen={() => setOpenDetail(openDetail === ds.filename ? '' : ds.filename)}
                onDelete={() => handleDelete(ds.filename)}
                onDownload={() => handleDownload(ds.filename)}
                onDuplicate={() => handleDuplicate(ds.filename)}
                tags={ds.tags}
              />
            </motion.div>
          ))}
        </motion.div>
      )}

      {/* Detail panel */}
      <AnimatePresence>
        {openDetail && (
          <motion.div
            key="detail"
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: 'auto' }}
            exit={{ opacity: 0, height: 0 }}
            transition={{ duration: 0.3 }}
            className="mt-6 overflow-hidden"
          >
            <DatasetDetailPanel filename={openDetail} onClose={() => setOpenDetail('')} />
          </motion.div>
        )}
      </AnimatePresence>

      {/* Import modal */}
      <ImportModal open={showImport} onClose={() => setShowImport(false)} />

      {/* Confirm single delete */}
      <ConfirmDialog
        open={!!confirmDelete}
        onClose={() => setConfirmDelete('')}
        onConfirm={executeDelete}
        title="Delete Dataset"
        description={`This will permanently delete "${confirmDelete}". This action cannot be undone.`}
        confirmLabel="Delete Dataset"
        loading={deleteDataset.isPending}
      />

      {/* Confirm bulk delete */}
      <ConfirmDialog
        open={confirmBulkDelete}
        onClose={() => setConfirmBulkDelete(false)}
        onConfirm={executeBulkDelete}
        title="Delete Datasets"
        description={`This will permanently delete ${selectedFiles.size} selected datasets. This action cannot be undone.`}
        confirmLabel={`Delete ${selectedFiles.size} Datasets`}
        loading={bulkDelete.isPending}
      />
    </PageShell>
  )
}
