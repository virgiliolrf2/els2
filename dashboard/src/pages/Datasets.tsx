import { useState, useCallback, useMemo } from 'react'
import { useDropzone } from 'react-dropzone'
import {
  CloudUpload, Database, FileText, Eye, Trash2, Scissors,
  BarChart3, Tag, AlertCircle, CheckCircle2,
} from 'lucide-react'
import PageShell from '@/components/layout/PageShell'
import Card from '@/components/ui/Card'
import Modal from '@/components/ui/Modal'
import Badge from '@/components/ui/Badge'
import Button from '@/components/ui/Button'
import Spinner from '@/components/ui/Spinner'
import EmptyState from '@/components/ui/EmptyState'
import {
  useDatasets, useUploadDataset, useDatasetPreview,
  useDatasetStats, useSplitDataset, useDeleteDataset,
  type ColumnStat,
} from '@/api/datasets'

const FORMAT_LABELS: Record<string, { label: string; variant: 'success' | 'info' | 'warning' | 'default' | 'purple' }> = {
  alpaca: { label: 'Alpaca', variant: 'success' },
  sharegpt: { label: 'ShareGPT', variant: 'purple' },
  preference: { label: 'Preference', variant: 'info' },
  raw_text: { label: 'Raw Text', variant: 'default' },
  ner: { label: 'NER', variant: 'warning' },
  custom: { label: 'Custom', variant: 'default' },
}

export default function Datasets() {
  const { data: datasets, isLoading } = useDatasets()
  const upload = useUploadDataset()
  const splitDataset = useSplitDataset()
  const deleteDataset = useDeleteDataset()

  const [previewFile, setPreviewFile] = useState('')
  const [statsFile, setStatsFile] = useState('')
  const [splitFile, setSplitFile] = useState('')
  const [deleteFile, setDeleteFile] = useState('')

  const { data: preview } = useDatasetPreview(previewFile)
  const { data: stats, isLoading: statsLoading } = useDatasetStats(statsFile)

  const onDrop = useCallback(
    (files: File[]) => {
      if (files[0]) upload.mutate(files[0])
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
    maxFiles: 1,
  })

  const sortedDatasets = useMemo(
    () => [...(datasets ?? [])].sort((a, b) => (b.uploaded_at ?? '').localeCompare(a.uploaded_at ?? '')),
    [datasets],
  )

  const handleSplit = () => {
    if (!splitFile) return
    splitDataset.mutate(
      { filename: splitFile, train_ratio: 0.8, val_ratio: 0.1, test_ratio: 0.1 },
      { onSuccess: () => setSplitFile('') },
    )
  }

  const handleDelete = () => {
    if (!deleteFile) return
    deleteDataset.mutate(deleteFile, { onSuccess: () => setDeleteFile('') })
  }

  return (
    <PageShell title="Datasets" subtitle="Upload, analyze, and manage your training data">
      {/* Upload zone */}
      <div
        {...getRootProps()}
        className={`
          flex flex-col items-center justify-center p-10 rounded-2xl border-2 border-dashed cursor-pointer transition-colors mb-8
          ${isDragActive ? 'border-brand-500 bg-brand-50' : 'border-gray-200 hover:border-gray-300 bg-white'}
        `}
      >
        <input {...getInputProps()} />
        {upload.isPending ? (
          <Spinner size="lg" />
        ) : (
          <>
            <CloudUpload className={`w-10 h-10 mb-3 ${isDragActive ? 'text-brand-500' : 'text-gray-400'}`} />
            <p className="text-sm font-medium text-gray-700">Drag & drop or click to upload</p>
            <p className="text-xs text-gray-500 mt-1">Supports JSON, JSONL, CSV, Parquet</p>
          </>
        )}
      </div>

      {/* Dataset list */}
      {isLoading ? (
        <div className="flex justify-center py-16"><Spinner size="lg" /></div>
      ) : !sortedDatasets.length ? (
        <EmptyState
          icon={<Database className="w-8 h-8" />}
          title="No datasets"
          description="Upload a dataset to get started"
        />
      ) : (
        <div className="space-y-2">
          {sortedDatasets.map((ds) => (
            <Card key={ds.filename} padding="sm" className="flex items-center gap-4">
              <div className="w-10 h-10 rounded-xl bg-gray-100 flex items-center justify-center shrink-0">
                <FileText className="w-5 h-5 text-gray-400" />
              </div>
              <div className="flex-1 min-w-0">
                <p className="text-sm font-semibold text-gray-900 truncate">{ds.filename}</p>
                <p className="text-xs text-gray-500">
                  {ds.rows.toLocaleString()} rows &middot; {ds.format} &middot; {ds.size}
                </p>
              </div>
              <div className="flex items-center gap-1">
                <button
                  onClick={() => setStatsFile(ds.filename)}
                  className="p-2 rounded-lg text-gray-400 hover:text-amber-500 hover:bg-amber-50 transition-colors"
                  title="Statistics"
                >
                  <BarChart3 className="w-4 h-4" />
                </button>
                <button
                  onClick={() => setPreviewFile(ds.filename)}
                  className="p-2 rounded-lg text-gray-400 hover:text-brand-500 hover:bg-brand-50 transition-colors"
                  title="Preview"
                >
                  <Eye className="w-4 h-4" />
                </button>
                <button
                  onClick={() => setSplitFile(ds.filename)}
                  className="p-2 rounded-lg text-gray-400 hover:text-blue-500 hover:bg-blue-50 transition-colors"
                  title="Split train/val/test"
                >
                  <Scissors className="w-4 h-4" />
                </button>
                <button
                  onClick={() => setDeleteFile(ds.filename)}
                  className="p-2 rounded-lg text-gray-400 hover:text-red-500 hover:bg-red-50 transition-colors"
                  title="Delete"
                >
                  <Trash2 className="w-4 h-4" />
                </button>
              </div>
            </Card>
          ))}
        </div>
      )}

      {/* Preview modal */}
      <Modal open={!!previewFile} onClose={() => setPreviewFile('')} title={`Preview: ${previewFile}`} size="lg">
        {preview ? (
          <div className="overflow-x-auto max-h-96">
            <table className="w-full text-sm">
              <thead className="sticky top-0 bg-white">
                <tr className="border-b border-gray-200">
                  {preview.columns.map((col) => (
                    <th key={col} className="text-left py-2 px-3 text-xs font-medium text-gray-500 uppercase">{col}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {preview.rows.slice(0, 20).map((row, i) => (
                  <tr key={i} className="border-b border-gray-50">
                    {preview.columns.map((col) => (
                      <td key={col} className="py-2 px-3 text-gray-700 max-w-xs truncate">{row[col]}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="flex justify-center py-8"><Spinner /></div>
        )}
      </Modal>

      {/* Stats modal */}
      <Modal open={!!statsFile} onClose={() => setStatsFile('')} title={`Statistics: ${statsFile}`} size="lg">
        {statsLoading ? (
          <div className="flex justify-center py-8"><Spinner /></div>
        ) : stats ? (
          <div className="space-y-4">
            {/* Summary */}
            <div className="grid grid-cols-3 gap-3">
              <div className="p-3 rounded-xl bg-gray-50">
                <p className="text-xs text-gray-500">Rows</p>
                <p className="text-lg font-semibold text-gray-900">{stats.total_rows.toLocaleString()}</p>
              </div>
              <div className="p-3 rounded-xl bg-gray-50">
                <p className="text-xs text-gray-500">Columns</p>
                <p className="text-lg font-semibold text-gray-900">{stats.columns.length}</p>
              </div>
              <div className="p-3 rounded-xl bg-gray-50">
                <p className="text-xs text-gray-500">Format</p>
                <div className="mt-1">
                  {stats.detected_format && FORMAT_LABELS[stats.detected_format] ? (
                    <Badge variant={FORMAT_LABELS[stats.detected_format].variant}>
                      <Tag className="w-3 h-3 mr-1" />
                      {FORMAT_LABELS[stats.detected_format].label}
                    </Badge>
                  ) : (
                    <span className="text-sm font-medium text-gray-900">{stats.format}</span>
                  )}
                </div>
              </div>
            </div>

            {/* Column details */}
            {stats.columns.length > 0 && (
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b border-gray-200">
                      <th className="text-left py-2 px-3 text-xs font-medium text-gray-500">Column</th>
                      <th className="text-left py-2 px-3 text-xs font-medium text-gray-500">Type</th>
                      <th className="text-right py-2 px-3 text-xs font-medium text-gray-500">Non-Null</th>
                      <th className="text-right py-2 px-3 text-xs font-medium text-gray-500">Unique</th>
                      <th className="text-right py-2 px-3 text-xs font-medium text-gray-500">Avg Len</th>
                      <th className="text-right py-2 px-3 text-xs font-medium text-gray-500">Quality</th>
                    </tr>
                  </thead>
                  <tbody>
                    {stats.columns.map((col: ColumnStat) => {
                      const qualityPct = col.total > 0 ? (col.non_null / col.total) * 100 : 0
                      return (
                        <tr key={col.name} className="border-b border-gray-50">
                          <td className="py-2 px-3 font-mono text-gray-900">{col.name}</td>
                          <td className="py-2 px-3">
                            <Badge variant={col.type === 'numeric' ? 'info' : 'default'}>
                              {col.type}
                            </Badge>
                          </td>
                          <td className="py-2 px-3 text-right text-gray-700">{col.non_null}/{col.total}</td>
                          <td className="py-2 px-3 text-right text-gray-700">{col.unique}</td>
                          <td className="py-2 px-3 text-right text-gray-700">{col.avg_length}</td>
                          <td className="py-2 px-3 text-right">
                            <span className={`inline-flex items-center gap-1 ${qualityPct >= 95 ? 'text-emerald-600' : qualityPct >= 80 ? 'text-amber-600' : 'text-red-600'}`}>
                              {qualityPct >= 95 ? <CheckCircle2 className="w-3 h-3" /> : <AlertCircle className="w-3 h-3" />}
                              {qualityPct.toFixed(0)}%
                            </span>
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        ) : null}
      </Modal>

      {/* Split confirmation */}
      <Modal open={!!splitFile} onClose={() => setSplitFile('')} title={`Split: ${splitFile}`} size="sm">
        <p className="text-sm text-gray-600 mb-4">
          Split this dataset into train (80%), validation (10%), and test (10%) sets?
        </p>
        <div className="flex gap-2 justify-end">
          <Button variant="ghost" onClick={() => setSplitFile('')}>Cancel</Button>
          <Button
            icon={<Scissors className="w-4 h-4" />}
            loading={splitDataset.isPending}
            onClick={handleSplit}
          >
            Split Dataset
          </Button>
        </div>
        {splitDataset.isSuccess && splitDataset.data && (
          <div className="mt-4 p-3 rounded-xl bg-emerald-50 text-sm text-emerald-700">
            <p className="font-medium mb-1">Split complete!</p>
            {splitDataset.data.splits.map((s) => (
              <p key={s.split}>{s.filename} — {s.rows.toLocaleString()} rows</p>
            ))}
          </div>
        )}
      </Modal>

      {/* Delete confirmation */}
      <Modal open={!!deleteFile} onClose={() => setDeleteFile('')} title="Delete Dataset" size="sm">
        <p className="text-sm text-gray-600 mb-4">
          Are you sure you want to delete <span className="font-medium text-gray-900">{deleteFile}</span>? This cannot be undone.
        </p>
        <div className="flex gap-2 justify-end">
          <Button variant="ghost" onClick={() => setDeleteFile('')}>Cancel</Button>
          <Button
            variant="danger"
            icon={<Trash2 className="w-4 h-4" />}
            loading={deleteDataset.isPending}
            onClick={handleDelete}
          >
            Delete
          </Button>
        </div>
      </Modal>
    </PageShell>
  )
}
