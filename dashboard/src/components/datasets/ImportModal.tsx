import { useState, useCallback, useEffect, useRef } from 'react'
import { useDropzone } from 'react-dropzone'
import { motion, AnimatePresence } from 'framer-motion'
import {
  CloudUpload, Download, FileText,
  CheckCircle2, AlertCircle, X, Loader2,
} from 'lucide-react'
import Modal from '@/components/ui/Modal'
import Tabs from '@/components/ui/Tabs'
import Button from '@/components/ui/Button'
import Input from '@/components/ui/Input'
import Select from '@/components/ui/Select'
import {
  useUploadDataset,
  useImportHFDataset,
  useImportURLDataset,
} from '@/api/datasets'
import { detectSource, sourceBadgeBg, type DetectedSource } from '@/utils/sourceDetector'
import SourceIcon from '@/components/ui/SourceIcon'

interface ImportModalProps {
  open: boolean
  onClose: () => void
}

interface UploadFileItem {
  file: File
  status: 'pending' | 'uploading' | 'done' | 'error'
  error?: string
}

const TABS = [
  { key: 'upload', label: 'Upload', icon: <CloudUpload className="w-4 h-4" /> },
  { key: 'import', label: 'Import', icon: <Download className="w-4 h-4" /> },
]

const SPLIT_OPTIONS = [
  { value: 'train', label: 'Train' },
  { value: 'test', label: 'Test' },
  { value: 'validation', label: 'Validation' },
  { value: 'all', label: 'All' },
]

// ── Upload Tab ──
function UploadTab() {
  const upload = useUploadDataset()
  const [files, setFiles] = useState<UploadFileItem[]>([])
  const [successCount, setSuccessCount] = useState(0)

  const onDrop = useCallback(
    (accepted: File[]) => {
      const newItems: UploadFileItem[] = accepted.map((f) => ({
        file: f,
        status: 'pending' as const,
      }))
      setFiles((prev) => [...prev, ...newItems])

      newItems.forEach((item) => {
        setFiles((prev) =>
          prev.map((f) =>
            f.file === item.file ? { ...f, status: 'uploading' } : f,
          ),
        )
        upload.mutate(item.file, {
          onSuccess: () => {
            setFiles((prev) =>
              prev.map((f) =>
                f.file === item.file ? { ...f, status: 'done' } : f,
              ),
            )
            setSuccessCount((c) => c + 1)
          },
          onError: (err) => {
            setFiles((prev) =>
              prev.map((f) =>
                f.file === item.file
                  ? { ...f, status: 'error', error: err instanceof Error ? err.message : String(err) }
                  : f,
              ),
            )
          },
        })
      })
    },
    [upload],
  )

  const { getRootProps, getInputProps, isDragActive } = useDropzone({
    onDrop,
    accept: {
      'application/json': ['.json', '.jsonl'],
      'text/csv': ['.csv'],
      'application/octet-stream': ['.parquet'],
    },
    multiple: true,
  })

  function removeFile(file: File) {
    setFiles((prev) => prev.filter((f) => f.file !== file))
  }

  return (
    <div className="space-y-4">
      <div
        {...getRootProps()}
        className={`
          flex flex-col items-center justify-center p-8 rounded-2xl border-2 border-dashed cursor-pointer transition-colors
          ${isDragActive ? 'border-brand-500 bg-brand-50' : 'border-white/10 hover:border-white/20 bg-white/[0.03]'}
        `}
      >
        <input {...getInputProps()} />
        <CloudUpload className={`w-8 h-8 mb-2 ${isDragActive ? 'text-brand-500' : 'text-gray-400'}`} />
        <p className="text-sm font-medium text-gray-300">
          Drag & drop files or click to browse
        </p>
        <p className="text-xs text-gray-500 mt-1">JSON, JSONL, CSV, Parquet</p>
      </div>

      <AnimatePresence>
        {files.map((item) => (
          <motion.div
            key={item.file.name + item.file.lastModified}
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: 'auto' }}
            exit={{ opacity: 0, height: 0 }}
            className="flex items-center gap-3 p-3 rounded-xl bg-white/5 border border-white/[0.06]"
          >
            <div className="w-8 h-8 rounded-lg bg-white/[0.06] flex items-center justify-center shrink-0">
              <FileText className="w-4 h-4 text-gray-400" />
            </div>
            <div className="flex-1 min-w-0">
              <p className="text-sm font-medium text-white truncate">
                {item.file.name}
              </p>
              <p className="text-xs text-gray-500">
                {(item.file.size / 1024).toFixed(1)} KB
              </p>
            </div>
            <div className="flex items-center gap-2 shrink-0">
              {item.status === 'uploading' && (
                <Loader2 className="w-4 h-4 animate-spin text-brand-500" />
              )}
              {item.status === 'done' && (
                <CheckCircle2 className="w-4 h-4 text-emerald-500" />
              )}
              {item.status === 'error' && (
                <span className="text-xs text-red-500" title={item.error}>
                  <AlertCircle className="w-4 h-4 text-red-500" />
                </span>
              )}
              {item.status !== 'uploading' && (
                <button
                  type="button"
                  onClick={() => removeFile(item.file)}
                  className="p-1 rounded-lg text-gray-400 hover:text-gray-300 hover:bg-white/10 transition-colors"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              )}
            </div>
          </motion.div>
        ))}
      </AnimatePresence>

      {successCount > 0 && (
        <div className="p-3 rounded-xl bg-emerald-500/10 border border-emerald-200/50">
          <div className="flex items-center gap-2 text-sm text-emerald-700">
            <CheckCircle2 className="w-4 h-4" />
            <span>
              {successCount} file{successCount !== 1 ? 's' : ''} uploaded
              successfully
            </span>
          </div>
        </div>
      )}
    </div>
  )
}

// ── Smart Import Tab ──
function SmartImportTab() {
  const importHF = useImportHFDataset()
  const importURL = useImportURLDataset()
  const [input, setInput] = useState('')
  const [detected, setDetected] = useState<DetectedSource | null>(null)
  const [split, setSplit] = useState('train')
  const [subset, setSubset] = useState('')
  const [filename, setFilename] = useState('')
  const debounceRef = useRef<ReturnType<typeof setTimeout>>()

  // Debounced source detection
  useEffect(() => {
    if (debounceRef.current) clearTimeout(debounceRef.current)
    if (!input.trim()) {
      setDetected(null)
      return
    }
    debounceRef.current = setTimeout(() => {
      setDetected(detectSource(input.trim(), 'dataset'))
    }, 300)
    return () => { if (debounceRef.current) clearTimeout(debounceRef.current) }
  }, [input])

  const isHF = detected?.source === 'huggingface' || detected?.source === 'hf-id'
  const isImporting = importHF.isPending || importURL.isPending
  const canImport = detected && detected.source !== 'invalid' && !isImporting

  function handleImport() {
    if (!canImport) return
    const id = detected.extractedId || input.trim()

    if (isHF) {
      importHF.mutate({
        dataset_id: id,
        split,
        subset: subset.trim() || undefined,
      })
    } else {
      importURL.mutate({
        url: input.trim(),
        filename: filename.trim() || undefined,
      })
    }
  }

  const result = importHF.data || importURL.data
  const error = importHF.error || importURL.error
  const isSuccess = importHF.isSuccess || importURL.isSuccess
  const isError = importHF.isError || importURL.isError

  return (
    <div className="space-y-4">
      <div>
        <Input
          label="URL or Identifier"
          placeholder="Paste a URL, HuggingFace ID (org/dataset), S3 path, etc."
          value={input}
          onChange={(e) => setInput(e.target.value)}
          hint="Supports HuggingFace, S3, Azure, GCS, GitHub, Kaggle, and direct URLs"
        />

        {/* Detected source badge */}
        {detected && detected.source !== 'invalid' && (
          <div className="mt-2">
            <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs font-medium border ${sourceBadgeBg(detected.color)}`}>
              <SourceIcon source={detected.source} className="w-4 h-4" />
              {detected.label}
              {detected.extractedId && (
                <span className="font-mono opacity-75 ml-1 truncate max-w-[200px]">
                  {detected.extractedId}
                </span>
              )}
            </span>
          </div>
        )}

        {/* Invalid source error */}
        {detected?.error && (
          <p className="mt-1.5 text-xs text-red-500">{detected.error}</p>
        )}
      </div>

      {/* HuggingFace-specific fields */}
      {isHF && (
        <>
          <Select
            label="Split"
            options={SPLIT_OPTIONS}
            value={split}
            onChange={(e) => setSplit(e.target.value)}
          />
          <Input
            label="Subset (optional)"
            placeholder="e.g. default"
            value={subset}
            onChange={(e) => setSubset(e.target.value)}
            hint="Leave empty for the default subset"
          />
        </>
      )}

      {/* Filename for URL imports */}
      {!isHF && detected && detected.source !== 'invalid' && (
        <Input
          label="Filename (optional)"
          placeholder="my-dataset.csv"
          value={filename}
          onChange={(e) => setFilename(e.target.value)}
          hint="Custom filename; auto-detected from URL if empty"
        />
      )}

      <div className="flex justify-end pt-2">
        <Button
          icon={<Download className="w-4 h-4" />}
          loading={isImporting}
          disabled={!canImport}
          onClick={handleImport}
        >
          Import Dataset
        </Button>
      </div>

      {isSuccess && result && (
        <div className="p-3 rounded-xl bg-emerald-500/10 border border-emerald-200/50">
          <div className="flex items-center gap-2 text-sm text-emerald-700">
            <CheckCircle2 className="w-4 h-4" />
            <span>
              Imported <strong>{(result as { filename: string }).filename}</strong>
              {'rows' in result && ` with ${(result as { rows: number }).rows.toLocaleString()} rows`}
              {'size' in result && ` (${((result as { size: number }).size / 1024).toFixed(1)} KB)`}
            </span>
          </div>
        </div>
      )}

      {isError && (
        <div className="p-3 rounded-xl bg-red-500/10 border border-red-200/50">
          <div className="flex items-center gap-2 text-sm text-red-700">
            <AlertCircle className="w-4 h-4" />
            <span>{error instanceof Error ? error.message : 'Import failed'}</span>
          </div>
        </div>
      )}
    </div>
  )
}

// ── Main Modal ──
export default function ImportModal({ open, onClose }: ImportModalProps) {
  const [activeTab, setActiveTab] = useState('upload')

  return (
    <Modal open={open} onClose={onClose} title="Import Dataset" size="lg">
      <Tabs tabs={TABS} activeTab={activeTab} onChange={setActiveTab} className="mb-5" />

      <AnimatePresence mode="wait">
        <motion.div
          key={activeTab}
          initial={{ opacity: 0, y: 6 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -6 }}
          transition={{ duration: 0.15 }}
        >
          {activeTab === 'upload' && <UploadTab />}
          {activeTab === 'import' && <SmartImportTab />}
        </motion.div>
      </AnimatePresence>
    </Modal>
  )
}
