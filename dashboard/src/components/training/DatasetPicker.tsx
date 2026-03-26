import { useState, useCallback } from 'react'
import { useDropzone } from 'react-dropzone'
import { CloudUpload, Database, Globe, Check, FileText } from 'lucide-react'
import { motion } from 'framer-motion'
import { useDatasets, useUploadDataset } from '@/api/datasets'
import Input from '@/components/ui/Input'
import Spinner from '@/components/ui/Spinner'

type SourceType = 'huggingface' | 'upload' | 'library'

interface Props {
  value: string
  onChange: (dataset: string) => void
}

export default function DatasetPicker({ value, onChange }: Props) {
  const [source, setSource] = useState<SourceType>('huggingface')
  const { data: datasets, isLoading: loadingDatasets } = useDatasets()
  const upload = useUploadDataset()

  const onDrop = useCallback(
    (files: File[]) => {
      if (files[0]) {
        upload.mutate(files[0], {
          onSuccess: (data) => onChange(data.filename),
        })
      }
    },
    [upload, onChange],
  )

  const { getRootProps, getInputProps, isDragActive } = useDropzone({
    onDrop,
    accept: {
      'application/json': ['.json', '.jsonl'],
      'text/csv': ['.csv'],
      'application/octet-stream': ['.parquet'],
    },
    maxFiles: 1,
  })

  const sources: { key: SourceType; label: string; icon: typeof Globe }[] = [
    { key: 'huggingface', label: 'HuggingFace', icon: Globe },
    { key: 'upload', label: 'Upload File', icon: CloudUpload },
    { key: 'library', label: 'My Datasets', icon: Database },
  ]

  return (
    <div className="space-y-5">
      {/* Source selector */}
      <div className="grid grid-cols-3 gap-3">
        {sources.map((s) => (
          <button
            key={s.key}
            onClick={() => setSource(s.key)}
            className={`
              flex flex-col items-center gap-2 p-4 rounded-xl border-2 transition-colors
              ${source === s.key
                ? 'border-brand-500 bg-brand-50'
                : 'border-white/[0.06] bg-white/5 hover:border-white/10'
              }
            `}
          >
            <s.icon className={`w-5 h-5 ${source === s.key ? 'text-brand-500' : 'text-gray-400'}`} />
            <span className={`text-sm font-medium ${source === s.key ? 'text-brand-400' : 'text-gray-400'}`}>
              {s.label}
            </span>
          </button>
        ))}
      </div>

      {/* HuggingFace input */}
      {source === 'huggingface' && (
        <Input
          placeholder="e.g. tatsu-lab/alpaca or philschmid/dolly-15k"
          hint="Enter a HuggingFace dataset ID"
          value={value}
          onChange={(e) => onChange(e.target.value)}
        />
      )}

      {/* Upload dropzone */}
      {source === 'upload' && (
        <div
          {...getRootProps()}
          className={`
            flex flex-col items-center justify-center p-10 rounded-xl border-2 border-dashed cursor-pointer transition-colors
            ${isDragActive ? 'border-brand-500 bg-brand-500/10' : 'border-white/10 hover:border-white/20 bg-white/[0.03]'}
          `}
        >
          <input {...getInputProps()} />
          {upload.isPending ? (
            <Spinner size="lg" />
          ) : (
            <>
              <CloudUpload className={`w-10 h-10 mb-3 ${isDragActive ? 'text-brand-500' : 'text-gray-400'}`} />
              <p className="text-sm font-medium text-gray-300">
                {isDragActive ? 'Drop file here' : 'Drag & drop or click to upload'}
              </p>
              <p className="text-xs text-gray-500 mt-1">JSON, JSONL, CSV, or Parquet</p>
            </>
          )}
        </div>
      )}

      {/* My datasets library */}
      {source === 'library' && (
        <div className="space-y-2">
          {loadingDatasets && <Spinner />}
          {datasets?.length === 0 && (
            <p className="text-sm text-gray-500 text-center py-8">No datasets uploaded yet</p>
          )}
          {datasets?.map((ds) => (
            <motion.button
              key={ds.filename}
              whileTap={{ scale: 0.99 }}
              onClick={() => onChange(ds.filename)}
              className={`
                w-full flex items-center gap-3 p-3 rounded-xl border-2 text-left transition-colors
                ${value === ds.filename
                  ? 'border-brand-500 bg-brand-50'
                  : 'border-white/[0.06] bg-white/5 hover:border-white/10'
                }
              `}
            >
              <FileText className="w-5 h-5 text-gray-400 shrink-0" />
              <div className="flex-1 min-w-0">
                <p className="text-sm font-medium text-white truncate">{ds.filename}</p>
                <p className="text-xs text-gray-500">{ds.rows} rows &middot; {ds.format} &middot; {ds.size}</p>
              </div>
              {value === ds.filename && (
                <Check className="w-4 h-4 text-brand-500 shrink-0" />
              )}
            </motion.button>
          ))}
        </div>
      )}

      {/* Selected indicator */}
      {value && (
        <div className="flex items-center gap-2 px-4 py-3 bg-emerald-500/10 rounded-xl border border-emerald-500/30">
          <Check className="w-4 h-4 text-emerald-500" />
          <span className="text-sm text-emerald-700 font-medium truncate">
            Dataset: <span className="font-mono">{value}</span>
          </span>
        </div>
      )}
    </div>
  )
}
