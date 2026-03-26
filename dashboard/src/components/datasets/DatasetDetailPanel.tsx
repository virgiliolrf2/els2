import { useState } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import {
  X, Download, Pencil, Copy,
  Table2, BarChart3, Wand2, Scissors,
} from 'lucide-react'
import Button from '@/components/ui/Button'
import Tabs from '@/components/ui/Tabs'
import Modal from '@/components/ui/Modal'
import Input from '@/components/ui/Input'
import Spinner from '@/components/ui/Spinner'
import DataTable from '@/components/datasets/DataTable'
import DataProfileGrid from '@/components/datasets/DataProfileGrid'
import TransformPanel from '@/components/datasets/TransformPanel'
import SplitConfigurator from '@/components/datasets/SplitConfigurator'
import {
  useDatasetStats,
  useDownloadDataset,
  useRenameDataset,
  useDuplicateDataset,
} from '@/api/datasets'

interface DatasetDetailPanelProps {
  filename: string
  onClose: () => void
}

const DETAIL_TABS = [
  { key: 'preview', label: 'Preview', icon: <Table2 className="w-4 h-4" /> },
  { key: 'profile', label: 'Profile', icon: <BarChart3 className="w-4 h-4" /> },
  { key: 'transform', label: 'Transform', icon: <Wand2 className="w-4 h-4" /> },
  { key: 'split', label: 'Split', icon: <Scissors className="w-4 h-4" /> },
]

export default function DatasetDetailPanel({
  filename,
  onClose,
}: DatasetDetailPanelProps) {
  const [activeTab, setActiveTab] = useState('preview')
  const [renameOpen, setRenameOpen] = useState(false)
  const [newName, setNewName] = useState('')

  const { data: stats, isLoading: statsLoading } = useDatasetStats(filename)
  const downloadMutation = useDownloadDataset()
  const renameMutation = useRenameDataset()
  const duplicateMutation = useDuplicateDataset()

  const columns = stats?.columns.map((c) => c.name) ?? []
  const totalRows = stats?.total_rows ?? 0

  function handleDownload() {
    downloadMutation.mutate(filename)
  }

  function handleRename() {
    if (!newName.trim()) return
    renameMutation.mutate(
      { filename, new_name: newName.trim() },
      {
        onSuccess: () => {
          setRenameOpen(false)
          setNewName('')
          onClose()
        },
      },
    )
  }

  function handleDuplicate() {
    duplicateMutation.mutate({ filename })
  }

  function openRenameModal() {
    const nameWithoutExt = filename.replace(/\.[^.]+$/, '')
    setNewName(nameWithoutExt)
    setRenameOpen(true)
  }

  return (
    <AnimatePresence>
      <motion.div
        initial={{ opacity: 0, height: 0 }}
        animate={{ opacity: 1, height: 'auto' }}
        exit={{ opacity: 0, height: 0 }}
        transition={{ duration: 0.3, ease: 'easeInOut' }}
        className="overflow-hidden"
      >
        <div className="bg-surface-2 rounded-2xl shadow-card border border-white/[0.06] mt-4">
          {/* Header */}
          <div className="flex items-center justify-between px-6 py-4 border-b border-white/[0.06]">
            <div className="flex items-center gap-3 min-w-0">
              <h2 className="text-lg font-display font-semibold text-white truncate">
                {filename}
              </h2>
            </div>

            <div className="flex items-center gap-2 shrink-0">
              <Button
                variant="ghost"
                size="sm"
                icon={<Download className="w-4 h-4" />}
                loading={downloadMutation.isPending}
                onClick={handleDownload}
              >
                Download
              </Button>
              <Button
                variant="ghost"
                size="sm"
                icon={<Pencil className="w-4 h-4" />}
                onClick={openRenameModal}
              >
                Rename
              </Button>
              <Button
                variant="ghost"
                size="sm"
                icon={<Copy className="w-4 h-4" />}
                loading={duplicateMutation.isPending}
                onClick={handleDuplicate}
              >
                Duplicate
              </Button>
              <button
                type="button"
                onClick={onClose}
                className="p-2 rounded-lg text-gray-400 hover:text-gray-300 hover:bg-white/10 transition-colors ml-2"
                title="Close"
              >
                <X className="w-5 h-5" />
              </button>
            </div>
          </div>

          {/* Tabs */}
          <div className="px-6 pt-2">
            <Tabs tabs={DETAIL_TABS} activeTab={activeTab} onChange={setActiveTab} />
          </div>

          {/* Content */}
          <div className="px-6 py-5">
            <AnimatePresence mode="wait">
              <motion.div
                key={activeTab}
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -8 }}
                transition={{ duration: 0.2 }}
              >
                {activeTab === 'preview' && (
                  <DataTable filename={filename} />
                )}

                {activeTab === 'profile' && (
                  <DataProfileGrid filename={filename} />
                )}

                {activeTab === 'transform' && (
                  statsLoading ? (
                    <div className="flex items-center justify-center py-16">
                      <Spinner size="lg" />
                    </div>
                  ) : (
                    <TransformPanel
                      filename={filename}
                      columns={columns}
                      onDone={() => setActiveTab('preview')}
                    />
                  )
                )}

                {activeTab === 'split' && (
                  statsLoading ? (
                    <div className="flex items-center justify-center py-16">
                      <Spinner size="lg" />
                    </div>
                  ) : (
                    <SplitConfigurator
                      filename={filename}
                      totalRows={totalRows}
                      onClose={() => setActiveTab('preview')}
                    />
                  )
                )}
              </motion.div>
            </AnimatePresence>
          </div>
        </div>
      </motion.div>

      {/* Rename modal */}
      <Modal open={renameOpen} onClose={() => setRenameOpen(false)} title="Rename Dataset" size="sm">
        <div className="space-y-4">
          <Input
            label="New name"
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            placeholder="dataset-name"
            hint="The file extension will be preserved"
          />
          <div className="flex gap-2 justify-end">
            <Button variant="ghost" onClick={() => setRenameOpen(false)}>
              Cancel
            </Button>
            <Button
              icon={<Pencil className="w-4 h-4" />}
              loading={renameMutation.isPending}
              disabled={!newName.trim()}
              onClick={handleRename}
            >
              Rename
            </Button>
          </div>
          {renameMutation.isError && (
            <p className="text-sm text-red-500">
              {renameMutation.error instanceof Error ? renameMutation.error.message : 'Rename failed'}
            </p>
          )}
        </div>
      </Modal>
    </AnimatePresence>
  )
}
