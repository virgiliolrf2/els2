import { useState } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import {
  Columns3, Filter, FileOutput, Pencil, Trash2,
  CheckCircle2, AlertCircle,
} from 'lucide-react'
import Card from '@/components/ui/Card'
import Button from '@/components/ui/Button'
import Input from '@/components/ui/Input'
import Select from '@/components/ui/Select'
import Badge from '@/components/ui/Badge'
import {
  useUpdateColumns,
  useFilterRows,
  useConvertDataset,
} from '@/api/datasets'

interface TransformPanelProps {
  filename: string
  columns: string[]
  onDone: () => void
}

interface ColumnConfig {
  original: string
  renamed: string
  drop: boolean
}

type FeedbackState = { type: 'success' | 'error'; message: string } | null

const OPERATOR_OPTIONS = [
  { value: 'contains', label: 'Contains' },
  { value: 'equals', label: 'Equals' },
  { value: 'gt', label: 'Greater than' },
  { value: 'lt', label: 'Less than' },
  { value: 'not_empty', label: 'Not empty' },
]

const FORMAT_OPTIONS = [
  { value: 'csv', label: 'CSV' },
  { value: 'jsonl', label: 'JSONL' },
  { value: 'json', label: 'JSON' },
]

// ── Section wrapper ──
function Section({
  title,
  icon,
  children,
}: {
  title: string
  icon: React.ReactNode
  children: React.ReactNode
}) {
  return (
    <Card padding="md" className="space-y-4">
      <div className="flex items-center gap-2">
        <div className="w-8 h-8 rounded-lg bg-brand-50 flex items-center justify-center text-brand-500 shrink-0">
          {icon}
        </div>
        <h3 className="text-sm font-semibold text-white">{title}</h3>
      </div>
      {children}
    </Card>
  )
}

// ── Inline feedback ──
function FeedbackBanner({ feedback }: { feedback: FeedbackState }) {
  if (!feedback) return null
  const isSuccess = feedback.type === 'success'

  return (
    <AnimatePresence>
      <motion.div
        initial={{ opacity: 0, height: 0 }}
        animate={{ opacity: 1, height: 'auto' }}
        exit={{ opacity: 0, height: 0 }}
        className={`
          flex items-center gap-2 text-sm px-3 py-2 rounded-xl border
          ${isSuccess
            ? 'bg-emerald-500/10 border-emerald-200/50 text-emerald-400'
            : 'bg-red-500/10 border-red-200/50 text-red-400'
          }
        `}
      >
        {isSuccess ? (
          <CheckCircle2 className="w-4 h-4 shrink-0" />
        ) : (
          <AlertCircle className="w-4 h-4 shrink-0" />
        )}
        {feedback.message}
      </motion.div>
    </AnimatePresence>
  )
}

// ── Column Operations ──
function ColumnOperations({
  filename,
  columns,
}: {
  filename: string
  columns: string[]
}) {
  const updateColumns = useUpdateColumns()
  const [configs, setConfigs] = useState<ColumnConfig[]>(
    columns.map((c) => ({ original: c, renamed: c, drop: false })),
  )
  const [feedback, setFeedback] = useState<FeedbackState>(null)

  function updateConfig(index: number, partial: Partial<ColumnConfig>) {
    setConfigs((prev) =>
      prev.map((c, i) => (i === index ? { ...c, ...partial } : c)),
    )
  }

  function handleApply() {
    const rename: Record<string, string> = {}
    const drop: string[] = []

    configs.forEach((c) => {
      if (c.drop) {
        drop.push(c.original)
      } else if (c.renamed !== c.original) {
        rename[c.original] = c.renamed
      }
    })

    if (Object.keys(rename).length === 0 && drop.length === 0) {
      setFeedback({ type: 'error', message: 'No changes to apply.' })
      return
    }

    updateColumns.mutate(
      { filename, rename: Object.keys(rename).length > 0 ? rename : undefined, drop: drop.length > 0 ? drop : undefined },
      {
        onSuccess: (data) => {
          setFeedback({
            type: 'success',
            message: `Columns updated. Current columns: ${data.columns.join(', ')}`,
          })
        },
        onError: (err) => {
          setFeedback({ type: 'error', message: err instanceof Error ? err.message : 'Operation failed' })
        },
      },
    )
  }

  return (
    <Section title="Column Operations" icon={<Columns3 className="w-4 h-4" />}>
      <div className="space-y-2 max-h-64 overflow-y-auto pr-1">
        {configs.map((config, i) => (
          <div
            key={config.original}
            className={`
              flex items-center gap-3 p-2.5 rounded-xl border transition-colors
              ${config.drop
                ? 'border-red-200 bg-red-500/10'
                : 'border-white/[0.06] bg-white/5'
              }
            `}
          >
            <div className="flex-1 min-w-0">
              <input
                type="text"
                value={config.renamed}
                onChange={(e) => updateConfig(i, { renamed: e.target.value })}
                disabled={config.drop}
                className={`
                  w-full text-sm font-mono px-2.5 py-1.5 rounded-lg border border-white/10 bg-white/5 text-white
                  focus:outline-none focus:ring-2 focus:ring-brand-500 focus:border-transparent
                  disabled:opacity-50 disabled:bg-white/[0.03]
                `}
                title={config.original}
              />
              {config.renamed !== config.original && !config.drop && (
                <p className="text-[10px] text-gray-400 mt-0.5 pl-1">
                  was: {config.original}
                </p>
              )}
            </div>
            <button
              type="button"
              onClick={() => updateConfig(i, { drop: !config.drop })}
              className={`
                p-2 rounded-lg transition-colors shrink-0
                ${config.drop
                  ? 'bg-red-500/20 text-red-400 hover:bg-red-500/30'
                  : 'text-gray-400 hover:text-red-500 hover:bg-red-500/10'
                }
              `}
              title={config.drop ? 'Keep column' : 'Drop column'}
            >
              <Trash2 className="w-4 h-4" />
            </button>
          </div>
        ))}
      </div>

      <FeedbackBanner feedback={feedback} />

      <div className="flex justify-end">
        <Button
          size="sm"
          icon={<Pencil className="w-4 h-4" />}
          loading={updateColumns.isPending}
          onClick={handleApply}
        >
          Apply Changes
        </Button>
      </div>
    </Section>
  )
}

// ── Row Filter ──
function RowFilter({
  filename,
  columns,
}: {
  filename: string
  columns: string[]
}) {
  const filterRows = useFilterRows()
  const [column, setColumn] = useState(columns[0] ?? '')
  const [operator, setOperator] = useState('contains')
  const [value, setValue] = useState('')
  const [saveAs, setSaveAs] = useState('')
  const [feedback, setFeedback] = useState<FeedbackState>(null)

  const columnOptions = columns.map((c) => ({ value: c, label: c }))

  function handleApply() {
    if (!column || !saveAs.trim()) {
      setFeedback({ type: 'error', message: 'Column and "Save as" filename are required.' })
      return
    }

    filterRows.mutate(
      {
        filename,
        column,
        operator,
        value,
        save_as: saveAs.trim(),
      },
      {
        onSuccess: (data) => {
          setFeedback({
            type: 'success',
            message: `Filtered dataset saved as "${data.new_filename}" with ${data.rows.toLocaleString()} rows.`,
          })
        },
        onError: (err) => {
          setFeedback({ type: 'error', message: err instanceof Error ? err.message : 'Operation failed' })
        },
      },
    )
  }

  return (
    <Section title="Row Filter" icon={<Filter className="w-4 h-4" />}>
      <div className="grid grid-cols-2 gap-3">
        <Select
          label="Column"
          options={columnOptions}
          value={column}
          onChange={(e) => setColumn(e.target.value)}
        />
        <Select
          label="Operator"
          options={OPERATOR_OPTIONS}
          value={operator}
          onChange={(e) => setOperator(e.target.value)}
        />
      </div>

      {operator !== 'not_empty' && (
        <Input
          label="Value"
          placeholder="Filter value..."
          value={value}
          onChange={(e) => setValue(e.target.value)}
        />
      )}

      <Input
        label="Save as"
        placeholder="filtered-dataset.jsonl"
        value={saveAs}
        onChange={(e) => setSaveAs(e.target.value)}
        hint="Filename for the filtered output"
      />

      <FeedbackBanner feedback={feedback} />

      <div className="flex justify-end">
        <Button
          size="sm"
          icon={<Filter className="w-4 h-4" />}
          loading={filterRows.isPending}
          onClick={handleApply}
        >
          Apply Filter
        </Button>
      </div>
    </Section>
  )
}

// ── Format Conversion ──
function FormatConversion({ filename }: { filename: string }) {
  const convertDataset = useConvertDataset()
  const [targetFormat, setTargetFormat] = useState('csv')
  const [feedback, setFeedback] = useState<FeedbackState>(null)

  const currentFormat = filename.split('.').pop()?.toLowerCase() ?? ''

  function handleConvert() {
    convertDataset.mutate(
      { filename, target_format: targetFormat },
      {
        onSuccess: (data) => {
          setFeedback({
            type: 'success',
            message: `Converted to "${data.new_filename}" with ${data.rows.toLocaleString()} rows.`,
          })
        },
        onError: (err) => {
          setFeedback({ type: 'error', message: err instanceof Error ? err.message : 'Operation failed' })
        },
      },
    )
  }

  return (
    <Section title="Format Conversion" icon={<FileOutput className="w-4 h-4" />}>
      <div className="flex items-center gap-3 text-sm">
        <span className="text-gray-500">Current format:</span>
        <Badge variant="default">{currentFormat.toUpperCase() || 'Unknown'}</Badge>
      </div>

      <Select
        label="Target Format"
        options={FORMAT_OPTIONS}
        value={targetFormat}
        onChange={(e) => setTargetFormat(e.target.value)}
      />

      <FeedbackBanner feedback={feedback} />

      <div className="flex justify-end">
        <Button
          size="sm"
          icon={<FileOutput className="w-4 h-4" />}
          loading={convertDataset.isPending}
          onClick={handleConvert}
        >
          Convert
        </Button>
      </div>
    </Section>
  )
}

// ── Main Panel ──
export default function TransformPanel({
  filename,
  columns,
  onDone,
}: TransformPanelProps) {
  return (
    <div className="space-y-6">
      <ColumnOperations filename={filename} columns={columns} />
      <RowFilter filename={filename} columns={columns} />
      <FormatConversion filename={filename} />

      <div className="flex justify-end pt-2">
        <Button variant="ghost" onClick={onDone}>
          Done
        </Button>
      </div>
    </div>
  )
}
