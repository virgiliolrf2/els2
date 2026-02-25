import { useState, useCallback } from 'react'
import { motion } from 'framer-motion'
import { Scissors, CheckCircle2, AlertCircle } from 'lucide-react'
import Card from '@/components/ui/Card'
import Slider from '@/components/ui/Slider'
import Input from '@/components/ui/Input'
import Button from '@/components/ui/Button'
import Badge from '@/components/ui/Badge'
import { useSplitDataset } from '@/api/datasets'

interface SplitConfiguratorProps {
  filename: string
  totalRows: number
  onClose: () => void
}

export default function SplitConfigurator({
  filename,
  totalRows,
  onClose,
}: SplitConfiguratorProps) {
  const splitMutation = useSplitDataset()

  const [train, setTrain] = useState(70)
  const [val, setVal] = useState(15)
  const [test, setTest] = useState(15)
  const [seed, setSeed] = useState(42)

  // Adjust other sliders proportionally when one changes,
  // keeping the sum at 100 and all values in [5, 90]
  const adjustRatios = useCallback(
    (
      changed: 'train' | 'val' | 'test',
      newValue: number,
    ) => {
      const MIN = 5
      const MAX = 90

      const clamped = Math.max(MIN, Math.min(MAX, newValue))
      const remaining = 100 - clamped

      if (changed === 'train') {
        const otherSum = val + test
        if (otherSum === 0) {
          setTrain(clamped)
          setVal(Math.round(remaining / 2))
          setTest(remaining - Math.round(remaining / 2))
        } else {
          const newVal = Math.max(MIN, Math.round((val / otherSum) * remaining))
          const newTest = Math.max(MIN, remaining - newVal)
          // Re-adjust if sum exceeds due to min clamping
          const total = clamped + newVal + newTest
          if (total !== 100) {
            const delta = total - 100
            setTrain(clamped)
            setVal(newVal)
            setTest(Math.max(MIN, newTest - delta))
          } else {
            setTrain(clamped)
            setVal(newVal)
            setTest(newTest)
          }
        }
      } else if (changed === 'val') {
        const otherSum = train + test
        if (otherSum === 0) {
          setVal(clamped)
          setTrain(Math.round(remaining / 2))
          setTest(remaining - Math.round(remaining / 2))
        } else {
          const newTrain = Math.max(MIN, Math.round((train / otherSum) * remaining))
          const newTest = Math.max(MIN, remaining - newTrain)
          const total = clamped + newTrain + newTest
          if (total !== 100) {
            const delta = total - 100
            setVal(clamped)
            setTrain(newTrain)
            setTest(Math.max(MIN, newTest - delta))
          } else {
            setVal(clamped)
            setTrain(newTrain)
            setTest(newTest)
          }
        }
      } else {
        const otherSum = train + val
        if (otherSum === 0) {
          setTest(clamped)
          setTrain(Math.round(remaining / 2))
          setVal(remaining - Math.round(remaining / 2))
        } else {
          const newTrain = Math.max(MIN, Math.round((train / otherSum) * remaining))
          const newVal = Math.max(MIN, remaining - newTrain)
          const total = clamped + newTrain + newVal
          if (total !== 100) {
            const delta = total - 100
            setTest(clamped)
            setTrain(newTrain)
            setVal(Math.max(MIN, newVal - delta))
          } else {
            setTest(clamped)
            setTrain(newTrain)
            setVal(newVal)
          }
        }
      }
    },
    [train, val, test],
  )

  const trainRows = Math.round(totalRows * (train / 100))
  const valRows = Math.round(totalRows * (val / 100))
  const testRows = totalRows - trainRows - valRows

  function handleSplit() {
    splitMutation.mutate({
      filename,
      train_ratio: train / 100,
      val_ratio: val / 100,
      test_ratio: test / 100,
      seed,
    })
  }

  return (
    <div className="space-y-6">
      {/* Sliders */}
      <Card padding="md" className="space-y-5">
        <Slider
          label={`Train — ${train}%`}
          value={train}
          onChange={(v) => adjustRatios('train', v)}
          min={5}
          max={90}
          step={5}
          hint={`${trainRows.toLocaleString()} rows`}
        />
        <Slider
          label={`Validation — ${val}%`}
          value={val}
          onChange={(v) => adjustRatios('val', v)}
          min={5}
          max={90}
          step={5}
          hint={`${valRows.toLocaleString()} rows`}
        />
        <Slider
          label={`Test — ${test}%`}
          value={test}
          onChange={(v) => adjustRatios('test', v)}
          min={5}
          max={90}
          step={5}
          hint={`${testRows.toLocaleString()} rows`}
        />

        {/* Ratio sum indicator */}
        <div className="flex items-center gap-2 text-xs text-gray-500">
          <span>Total:</span>
          <span className={`font-medium ${train + val + test === 100 ? 'text-emerald-600' : 'text-red-600'}`}>
            {train + val + test}%
          </span>
        </div>
      </Card>

      {/* Split preview */}
      <Card padding="md">
        <p className="text-sm font-medium text-gray-700 mb-3">Split Preview</p>
        <div className="flex rounded-xl overflow-hidden h-8">
          <motion.div
            className="bg-emerald-500 flex items-center justify-center"
            style={{ width: `${train}%` }}
            layout
            transition={{ duration: 0.3 }}
          >
            <span className="text-[10px] font-semibold text-white truncate px-1">
              Train {train}%
            </span>
          </motion.div>
          <motion.div
            className="bg-amber-500 flex items-center justify-center"
            style={{ width: `${val}%` }}
            layout
            transition={{ duration: 0.3 }}
          >
            <span className="text-[10px] font-semibold text-white truncate px-1">
              Val {val}%
            </span>
          </motion.div>
          <motion.div
            className="bg-blue-500 flex items-center justify-center"
            style={{ width: `${test}%` }}
            layout
            transition={{ duration: 0.3 }}
          >
            <span className="text-[10px] font-semibold text-white truncate px-1">
              Test {test}%
            </span>
          </motion.div>
        </div>
        <div className="grid grid-cols-3 gap-3 mt-3 text-center">
          <div>
            <Badge variant="success">Train</Badge>
            <p className="text-sm font-semibold text-gray-900 mt-1">
              {trainRows.toLocaleString()}
            </p>
            <p className="text-xs text-gray-500">rows</p>
          </div>
          <div>
            <Badge variant="warning">Validation</Badge>
            <p className="text-sm font-semibold text-gray-900 mt-1">
              {valRows.toLocaleString()}
            </p>
            <p className="text-xs text-gray-500">rows</p>
          </div>
          <div>
            <Badge variant="info">Test</Badge>
            <p className="text-sm font-semibold text-gray-900 mt-1">
              {testRows.toLocaleString()}
            </p>
            <p className="text-xs text-gray-500">rows</p>
          </div>
        </div>
      </Card>

      {/* Seed */}
      <Input
        label="Random Seed"
        type="number"
        value={String(seed)}
        onChange={(e) => setSeed(Number(e.target.value))}
        hint="For reproducible splits"
      />

      {/* Actions */}
      <div className="flex items-center gap-3 justify-end">
        <Button variant="ghost" onClick={onClose}>
          Cancel
        </Button>
        <Button
          icon={<Scissors className="w-4 h-4" />}
          loading={splitMutation.isPending}
          onClick={handleSplit}
        >
          Split Dataset
        </Button>
      </div>

      {/* Success */}
      {splitMutation.isSuccess && splitMutation.data && (
        <motion.div
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          className="p-4 rounded-xl bg-emerald-50 border border-emerald-200/50"
        >
          <div className="flex items-center gap-2 text-sm font-medium text-emerald-700 mb-2">
            <CheckCircle2 className="w-4 h-4" />
            Split complete!
          </div>
          <div className="space-y-1">
            {splitMutation.data.splits.map((s) => (
              <p key={s.split} className="text-sm text-emerald-600">
                <span className="font-mono">{s.filename}</span> — {s.rows.toLocaleString()} rows
              </p>
            ))}
          </div>
        </motion.div>
      )}

      {/* Error */}
      {splitMutation.isError && (
        <div className="p-4 rounded-xl bg-red-50 border border-red-200/50">
          <div className="flex items-center gap-2 text-sm text-red-700">
            <AlertCircle className="w-4 h-4" />
            {splitMutation.error instanceof Error ? splitMutation.error.message : 'Failed to split dataset'}
          </div>
        </div>
      )}
    </div>
  )
}
