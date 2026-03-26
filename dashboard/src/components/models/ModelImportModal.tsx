import { useState, useEffect, useRef, useCallback } from 'react'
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
import { useRegisterModel } from '@/api/registry'
import { useVerifyModel, useUploadModel } from '@/api/models'
import {
  detectSource,
  detectModelFamily,
  sourceBadgeBg,
  SUPPORTED_MODEL_FAMILIES,
  type DetectedSource,
} from '@/utils/sourceDetector'
import SourceIcon from '@/components/ui/SourceIcon'

interface ModelImportModalProps {
  open: boolean
  onClose: () => void
}

const TABS = [
  { key: 'upload', label: 'Upload', icon: <CloudUpload className="w-4 h-4" /> },
  { key: 'import', label: 'Import', icon: <Download className="w-4 h-4" /> },
]

const MODEL_EXTENSIONS = {
  'application/octet-stream': ['.safetensors', '.bin', '.gguf', '.onnx', '.pt', '.pth'],
}

// ── Upload Tab ──
function ModelUploadTab({ onClose }: { onClose: () => void }) {
  const uploadModel = useUploadModel()
  const registerModel = useRegisterModel()
  const [file, setFile] = useState<File | null>(null)
  const [name, setName] = useState('')
  const [uploading, setUploading] = useState(false)
  const [done, setDone] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const onDrop = useCallback((accepted: File[]) => {
    if (accepted.length > 0) {
      setFile(accepted[0])
      setError(null)
      if (!name) {
        // Auto-fill name from filename (strip extension)
        const fname = accepted[0].name.replace(/\.(safetensors|bin|gguf|onnx|pt|pth)$/i, '')
        setName(fname)
      }
    }
  }, [name])

  const { getRootProps, getInputProps, isDragActive } = useDropzone({
    onDrop,
    accept: MODEL_EXTENSIONS,
    multiple: false,
  })

  async function handleUpload() {
    if (!file || !name.trim()) return
    setUploading(true)
    setError(null)
    try {
      const result = await uploadModel.mutateAsync(file)
      await registerModel.mutateAsync({
        name: name.trim(),
        model_path: result.model_path,
      })
      setDone(true)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Upload failed')
    } finally {
      setUploading(false)
    }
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
          Drag & drop a model file or click to browse
        </p>
        <p className="text-xs text-gray-500 mt-1">.safetensors, .bin, .gguf, .onnx, .pt, .pth</p>
      </div>

      {file && (
        <div className="flex items-center gap-3 p-3 rounded-xl bg-white/5 border border-white/[0.06]">
          <div className="w-8 h-8 rounded-lg bg-white/[0.06] flex items-center justify-center shrink-0">
            <FileText className="w-4 h-4 text-gray-400" />
          </div>
          <div className="flex-1 min-w-0">
            <p className="text-sm font-medium text-white truncate">{file.name}</p>
            <p className="text-xs text-gray-500">{(file.size / (1024 * 1024)).toFixed(1)} MB</p>
          </div>
          <button
            type="button"
            onClick={() => { setFile(null); setError(null) }}
            className="p-1 rounded-lg text-gray-400 hover:text-gray-300 hover:bg-white/10 transition-colors"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      <Input
        label="Model Name"
        placeholder="e.g. my-llama-finetuned"
        value={name}
        onChange={(e) => setName(e.target.value)}
        required
      />

      <div className="flex justify-end pt-2">
        <Button
          icon={<CloudUpload className="w-4 h-4" />}
          loading={uploading}
          disabled={!file || !name.trim() || uploading}
          onClick={handleUpload}
        >
          Upload & Register
        </Button>
      </div>

      {done && (
        <div className="p-3 rounded-xl bg-emerald-500/10 border border-emerald-200/50">
          <div className="flex items-center gap-2 text-sm text-emerald-700">
            <CheckCircle2 className="w-4 h-4" />
            <span>Model uploaded and registered successfully</span>
          </div>
        </div>
      )}

      {error && (
        <div className="p-3 rounded-xl bg-red-500/10 border border-red-200/50">
          <div className="flex items-center gap-2 text-sm text-red-700">
            <AlertCircle className="w-4 h-4" />
            <span>{error}</span>
          </div>
        </div>
      )}
    </div>
  )
}

// ── Smart Import Tab ──
function SmartModelImportTab({ onClose }: { onClose: () => void }) {
  const verifyModel = useVerifyModel()
  const registerModel = useRegisterModel()
  const [input, setInput] = useState('')
  const [detected, setDetected] = useState<DetectedSource | null>(null)
  const [registering, setRegistering] = useState(false)
  const [done, setDone] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const debounceRef = useRef<ReturnType<typeof setTimeout>>()

  // Debounced source detection
  useEffect(() => {
    if (debounceRef.current) clearTimeout(debounceRef.current)
    if (!input.trim()) {
      setDetected(null)
      verifyModel.reset()
      return
    }
    debounceRef.current = setTimeout(() => {
      const result = detectSource(input.trim(), 'model')
      setDetected(result)

      // Auto-verify HuggingFace identifiers
      const id = result.extractedId || input.trim()
      if (result.source === 'hf-id' || result.source === 'huggingface') {
        verifyModel.mutate(id)
      }
    }, 400)
    return () => { if (debounceRef.current) clearTimeout(debounceRef.current) }
  }, [input]) // eslint-disable-line react-hooks/exhaustive-deps

  const isHF = detected?.source === 'huggingface' || detected?.source === 'hf-id'
  const modelId = detected?.extractedId || input.trim()
  const family = isHF && modelId ? detectModelFamily(modelId) : null
  const isVerified = verifyModel.isSuccess && verifyModel.data?.valid
  const isUnsupported = isVerified && !family

  async function handleImport() {
    if (!modelId) return
    setRegistering(true)
    setError(null)
    try {
      await registerModel.mutateAsync({
        name: modelId.split('/').pop() || modelId,
        model_path: modelId,
        config: {
          source: detected?.source,
          original_input: input.trim(),
          ...(verifyModel.data?.valid ? {
            parameters: verifyModel.data.parameters,
            pipeline_tag: verifyModel.data.pipeline_tag,
          } : {}),
        },
      })
      setDone(true)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Import failed')
    } finally {
      setRegistering(false)
    }
  }

  return (
    <div className="space-y-4">
      <div>
        <Input
          label="Model URL or Identifier"
          placeholder="e.g. meta-llama/Llama-3.1-8B or https://huggingface.co/..."
          value={input}
          onChange={(e) => { setInput(e.target.value); setDone(false); setError(null) }}
          hint="Paste a HuggingFace model ID, URL, or path"
        />

        {/* Detected source badge */}
        {detected && detected.source !== 'invalid' && (
          <div className="mt-2">
            <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs font-medium border ${sourceBadgeBg(detected.color)}`}>
              <SourceIcon source={detected.source} className="w-4 h-4" />
              {detected.label}
            </span>
          </div>
        )}

        {detected?.error && (
          <p className="mt-1.5 text-xs text-red-500">{detected.error}</p>
        )}
      </div>

      {/* Verification loading */}
      {verifyModel.isPending && (
        <div className="flex items-center gap-2 text-sm text-gray-500">
          <Loader2 className="w-4 h-4 animate-spin" />
          Verifying model on HuggingFace...
        </div>
      )}

      {/* Verification success: model valid + supported family */}
      {isVerified && family && (
        <div className="p-4 rounded-xl bg-emerald-500/10 border border-emerald-200/50">
          <div className="flex items-center gap-2 text-sm font-medium text-emerald-800 mb-2">
            <CheckCircle2 className="w-4 h-4" />
            Model verified — supported ({family})
          </div>
          <div className="grid grid-cols-2 gap-2 text-xs text-emerald-700">
            {verifyModel.data?.parameters && (
              <div>
                <span className="text-emerald-500">Parameters:</span>{' '}
                {(verifyModel.data.parameters / 1e9).toFixed(1)}B
              </div>
            )}
            {verifyModel.data?.vram_estimate_gb && (
              <div>
                <span className="text-emerald-500">VRAM (fp16):</span>{' '}
                {verifyModel.data.vram_estimate_gb} GB
              </div>
            )}
            {verifyModel.data?.downloads != null && (
              <div>
                <span className="text-emerald-500">Downloads:</span>{' '}
                {verifyModel.data.downloads.toLocaleString()}
              </div>
            )}
            {verifyModel.data?.pipeline_tag && (
              <div>
                <span className="text-emerald-500">Type:</span>{' '}
                {verifyModel.data.pipeline_tag}
              </div>
            )}
          </div>
        </div>
      )}

      {/* Verification success but unsupported model family */}
      {isUnsupported && (
        <div className="p-4 rounded-xl bg-red-500/10 border border-red-200/50">
          <div className="flex items-center gap-2 text-sm font-medium text-red-800 mb-3">
            <AlertCircle className="w-4 h-4" />
            Model found but uses an unsupported architecture
          </div>
          <p className="text-xs text-red-600 mb-3">
            Elysium supports the following model families for training:
          </p>
          <div className="flex flex-wrap gap-1.5">
            {SUPPORTED_MODEL_FAMILIES.map((f) => (
              <span
                key={f}
                className="px-2 py-0.5 rounded-md bg-red-100/80 text-[11px] font-mono text-red-700"
              >
                {f}
              </span>
            ))}
          </div>
        </div>
      )}

      {/* Verification failure */}
      {verifyModel.isSuccess && !verifyModel.data?.valid && (
        <div className="p-3 rounded-xl bg-red-500/10 border border-red-200/50">
          <div className="flex items-center gap-2 text-sm text-red-700">
            <AlertCircle className="w-4 h-4" />
            <span>{verifyModel.data?.error || 'Model not found'}</span>
          </div>
        </div>
      )}

      {verifyModel.isError && (
        <div className="p-3 rounded-xl bg-red-500/10 border border-red-200/50">
          <div className="flex items-center gap-2 text-sm text-red-700">
            <AlertCircle className="w-4 h-4" />
            <span>{verifyModel.error instanceof Error ? verifyModel.error.message : 'Verification failed'}</span>
          </div>
        </div>
      )}

      <div className="flex justify-end pt-2">
        <Button
          icon={<Download className="w-4 h-4" />}
          loading={registering}
          disabled={
            !detected ||
            detected.source === 'invalid' ||
            registering ||
            (isHF && !isVerified) ||
            isUnsupported ||
            done
          }
          onClick={handleImport}
        >
          Import Model
        </Button>
      </div>

      {done && (
        <div className="p-3 rounded-xl bg-emerald-500/10 border border-emerald-200/50">
          <div className="flex items-center gap-2 text-sm text-emerald-700">
            <CheckCircle2 className="w-4 h-4" />
            <span>Model imported and registered successfully</span>
          </div>
        </div>
      )}

      {error && (
        <div className="p-3 rounded-xl bg-red-500/10 border border-red-200/50">
          <div className="flex items-center gap-2 text-sm text-red-700">
            <AlertCircle className="w-4 h-4" />
            <span>{error}</span>
          </div>
        </div>
      )}
    </div>
  )
}

// ── Main Modal ──
export default function ModelImportModal({ open, onClose }: ModelImportModalProps) {
  const [activeTab, setActiveTab] = useState('import')

  return (
    <Modal open={open} onClose={onClose} title="Import Model" size="lg">
      <Tabs tabs={TABS} activeTab={activeTab} onChange={setActiveTab} className="mb-5" />

      <AnimatePresence mode="wait">
        <motion.div
          key={activeTab}
          initial={{ opacity: 0, y: 6 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -6 }}
          transition={{ duration: 0.15 }}
        >
          {activeTab === 'upload' && <ModelUploadTab onClose={onClose} />}
          {activeTab === 'import' && <SmartModelImportTab onClose={onClose} />}
        </motion.div>
      </AnimatePresence>
    </Modal>
  )
}
