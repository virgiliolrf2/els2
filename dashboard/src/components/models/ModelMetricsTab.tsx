import { motion } from 'framer-motion'
import { TrendingDown, TrendingUp, Activity, BarChart3 } from 'lucide-react'
import {
  LineChart,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  Legend,
} from 'recharts'
import Card from '@/components/ui/Card'
import Spinner from '@/components/ui/Spinner'
import type { RegistryModel } from '@/api/registry'
import { useJobMetrics } from '@/api/jobs'

interface ModelMetricsTabProps {
  model: RegistryModel
}

/** Determine if lower or higher is better for common metric names. */
function metricSentiment(key: string): 'good' | 'bad' | 'neutral' {
  const lower = key.toLowerCase()
  if (lower.includes('loss') || lower.includes('error') || lower.includes('perplexity'))
    return 'bad'
  if (
    lower.includes('accuracy') ||
    lower.includes('f1') ||
    lower.includes('precision') ||
    lower.includes('recall') ||
    lower.includes('bleu') ||
    lower.includes('rouge') ||
    lower.includes('auc')
  )
    return 'good'
  return 'neutral'
}

function metricColor(sentiment: 'good' | 'bad' | 'neutral'): string {
  switch (sentiment) {
    case 'good':
      return 'text-emerald-600'
    case 'bad':
      return 'text-amber-600'
    default:
      return 'text-gray-300'
  }
}

function metricBg(sentiment: 'good' | 'bad' | 'neutral'): string {
  switch (sentiment) {
    case 'good':
      return 'bg-emerald-500/10'
    case 'bad':
      return 'bg-amber-500/10'
    default:
      return 'bg-white/[0.03]'
  }
}

function metricIcon(sentiment: 'good' | 'bad' | 'neutral') {
  switch (sentiment) {
    case 'good':
      return <TrendingUp className="w-4 h-4 text-emerald-500" />
    case 'bad':
      return <TrendingDown className="w-4 h-4 text-amber-500" />
    default:
      return <BarChart3 className="w-4 h-4 text-gray-400" />
  }
}

function formatValue(value: number): string {
  if (Math.abs(value) >= 1000) return value.toLocaleString('en-US', { maximumFractionDigits: 2 })
  if (Math.abs(value) < 0.0001) return value.toExponential(3)
  if (Math.abs(value) < 1) return value.toFixed(4)
  return value.toFixed(2)
}

export default function ModelMetricsTab({ model }: ModelMetricsTabProps) {
  const hasJobId = !!model.job_id
  const {
    data: jobMetrics,
    isLoading: metricsLoading,
  } = useJobMetrics(model.job_id ?? '', hasJobId)

  const metricEntries = Object.entries(model.metrics)

  // Build chart data for loss and learning rate
  const chartData =
    jobMetrics?.steps?.map((step, i) => ({
      step,
      loss: jobMetrics.loss[i],
      lr: jobMetrics.lr[i],
    })) ?? []

  return (
    <motion.div
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.3 }}
      className="space-y-6"
    >
      {/* Metric Cards */}
      {metricEntries.length > 0 && (
        <div>
          <h3 className="text-sm font-semibold text-gray-300 mb-3 flex items-center gap-2">
            <Activity className="w-4 h-4 text-brand-500" />
            Model Metrics
          </h3>
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-3">
            {metricEntries.map(([key, value], index) => {
              const sentiment = metricSentiment(key)
              return (
                <motion.div
                  key={key}
                  initial={{ opacity: 0, y: 8 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ delay: index * 0.05 }}
                >
                  <Card padding="sm" hover>
                    <div className="flex items-start justify-between mb-2">
                      <p className="text-xs text-gray-500 uppercase tracking-wider">
                        {key.replace(/_/g, ' ')}
                      </p>
                      <div className={`p-1 rounded-md ${metricBg(sentiment)}`}>
                        {metricIcon(sentiment)}
                      </div>
                    </div>
                    <p className={`text-xl font-semibold font-mono ${metricColor(sentiment)}`}>
                      {formatValue(value)}
                    </p>
                  </Card>
                </motion.div>
              )
            })}
          </div>
        </div>
      )}

      {metricEntries.length === 0 && (
        <Card padding="lg">
          <div className="text-center text-gray-400 py-6">
            <BarChart3 className="w-8 h-8 mx-auto mb-2 opacity-50" />
            <p className="text-sm">No metrics recorded for this model.</p>
          </div>
        </Card>
      )}

      {/* Training Curves */}
      {hasJobId && (
        <div className="space-y-4">
          <h3 className="text-sm font-semibold text-gray-300 flex items-center gap-2">
            <TrendingDown className="w-4 h-4 text-brand-500" />
            Training Curves
          </h3>

          {metricsLoading && (
            <Card padding="lg">
              <div className="flex items-center justify-center py-12">
                <Spinner size="lg" />
              </div>
            </Card>
          )}

          {!metricsLoading && chartData.length > 0 && (
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              {/* Loss Curve */}
              <Card padding="md">
                <p className="text-sm font-medium text-gray-300 mb-4">Training Loss</p>
                <div className="h-64">
                  <ResponsiveContainer width="100%" height="100%">
                    <LineChart data={chartData}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#f3f4f6" />
                      <XAxis
                        dataKey="step"
                        tick={{ fontSize: 11, fill: '#9ca3af' }}
                        axisLine={{ stroke: '#e5e7eb' }}
                        tickLine={false}
                        label={{ value: 'Step', position: 'insideBottomRight', offset: -5, fontSize: 11, fill: '#9ca3af' }}
                      />
                      <YAxis
                        tick={{ fontSize: 11, fill: '#9ca3af' }}
                        axisLine={{ stroke: '#e5e7eb' }}
                        tickLine={false}
                        tickFormatter={(v: number) => v.toFixed(3)}
                      />
                      <Tooltip
                        contentStyle={{
                          backgroundColor: 'white',
                          border: '1px solid #e5e7eb',
                          borderRadius: '12px',
                          fontSize: '12px',
                          boxShadow: '0 4px 12px -2px rgb(0 0 0 / 0.08)',
                        }}
                        formatter={(value: number) => [value.toFixed(4), 'Loss']}
                      />
                      <Line
                        type="monotone"
                        dataKey="loss"
                        stroke="#10b981"
                        strokeWidth={2}
                        dot={false}
                        activeDot={{ r: 4, fill: '#10b981', stroke: 'white', strokeWidth: 2 }}
                      />
                    </LineChart>
                  </ResponsiveContainer>
                </div>
              </Card>

              {/* Learning Rate Curve */}
              <Card padding="md">
                <p className="text-sm font-medium text-gray-300 mb-4">Learning Rate</p>
                <div className="h-64">
                  <ResponsiveContainer width="100%" height="100%">
                    <LineChart data={chartData}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#f3f4f6" />
                      <XAxis
                        dataKey="step"
                        tick={{ fontSize: 11, fill: '#9ca3af' }}
                        axisLine={{ stroke: '#e5e7eb' }}
                        tickLine={false}
                        label={{ value: 'Step', position: 'insideBottomRight', offset: -5, fontSize: 11, fill: '#9ca3af' }}
                      />
                      <YAxis
                        tick={{ fontSize: 11, fill: '#9ca3af' }}
                        axisLine={{ stroke: '#e5e7eb' }}
                        tickLine={false}
                        tickFormatter={(v: number) => v.toExponential(1)}
                      />
                      <Tooltip
                        contentStyle={{
                          backgroundColor: 'white',
                          border: '1px solid #e5e7eb',
                          borderRadius: '12px',
                          fontSize: '12px',
                          boxShadow: '0 4px 12px -2px rgb(0 0 0 / 0.08)',
                        }}
                        formatter={(value: number) => [value.toExponential(3), 'LR']}
                      />
                      <Line
                        type="monotone"
                        dataKey="lr"
                        stroke="#06b6d4"
                        strokeWidth={2}
                        dot={false}
                        activeDot={{ r: 4, fill: '#06b6d4', stroke: 'white', strokeWidth: 2 }}
                      />
                    </LineChart>
                  </ResponsiveContainer>
                </div>
              </Card>
            </div>
          )}

          {!metricsLoading && chartData.length === 0 && (
            <Card padding="md">
              <div className="text-center text-gray-400 py-8">
                <p className="text-sm">
                  No training curve data available for job{' '}
                  <span className="font-mono text-gray-500">{model.job_id}</span>.
                </p>
              </div>
            </Card>
          )}
        </div>
      )}

      {/* Combined overview chart if we have both metrics and job data */}
      {!metricsLoading && chartData.length > 0 && metricEntries.length > 0 && (
        <Card padding="md">
          <p className="text-sm font-medium text-gray-300 mb-4">
            Loss &amp; Learning Rate (Combined)
          </p>
          <div className="h-72">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={chartData}>
                <CartesianGrid strokeDasharray="3 3" stroke="#f3f4f6" />
                <XAxis
                  dataKey="step"
                  tick={{ fontSize: 11, fill: '#9ca3af' }}
                  axisLine={{ stroke: '#e5e7eb' }}
                  tickLine={false}
                />
                <YAxis
                  yAxisId="loss"
                  tick={{ fontSize: 11, fill: '#9ca3af' }}
                  axisLine={false}
                  tickLine={false}
                  tickFormatter={(v: number) => v.toFixed(3)}
                />
                <YAxis
                  yAxisId="lr"
                  orientation="right"
                  tick={{ fontSize: 11, fill: '#9ca3af' }}
                  axisLine={false}
                  tickLine={false}
                  tickFormatter={(v: number) => v.toExponential(1)}
                />
                <Tooltip
                  contentStyle={{
                    backgroundColor: 'white',
                    border: '1px solid #e5e7eb',
                    borderRadius: '12px',
                    fontSize: '12px',
                    boxShadow: '0 4px 12px -2px rgb(0 0 0 / 0.08)',
                  }}
                />
                <Legend
                  wrapperStyle={{ fontSize: '12px' }}
                />
                <Line
                  yAxisId="loss"
                  type="monotone"
                  dataKey="loss"
                  name="Loss"
                  stroke="#10b981"
                  strokeWidth={2}
                  dot={false}
                />
                <Line
                  yAxisId="lr"
                  type="monotone"
                  dataKey="lr"
                  name="Learning Rate"
                  stroke="#06b6d4"
                  strokeWidth={2}
                  dot={false}
                  strokeDasharray="5 5"
                />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </Card>
      )}
    </motion.div>
  )
}
