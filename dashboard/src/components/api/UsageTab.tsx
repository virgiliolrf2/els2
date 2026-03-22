import { useState } from 'react'
import { motion } from 'framer-motion'
import {
  AreaChart, Area, BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer,
} from 'recharts'
import Card from '@/components/ui/Card'
import Spinner from '@/components/ui/Spinner'
import { staggerContainer, staggerItem } from '@/lib/motion'
import { useUsageDaily, useUsageAnalytics } from '@/api/api-commercial'

function fmt(n: number): string {
  if (n >= 1_000_000_000) return `${(n / 1_000_000_000).toFixed(1)}B`
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`
  return n.toFixed(0)
}

const periods = [
  { key: 7, label: '7d' },
  { key: 30, label: '30d' },
  { key: 90, label: '90d' },
]

export default function UsageTab() {
  const [days, setDays] = useState(30)
  const { data: daily, isLoading: loadingDaily } = useUsageDaily(days)
  const { data: analytics, isLoading: loadingAnalytics } = useUsageAnalytics(days)

  const loading = loadingDaily || loadingAnalytics

  if (loading) return <div className="flex justify-center py-20"><Spinner /></div>

  const a = analytics ?? { total_requests: 0, total_tokens: 0, total_cost: 0, avg_latency: 0, cache_hit_rate: 0, by_model: [] }

  return (
    <motion.div variants={staggerContainer} initial="hidden" animate="visible" className="space-y-6">
      {/* Period selector */}
      <div className="flex items-center gap-2">
        {periods.map((p) => (
          <button
            key={p.key}
            onClick={() => setDays(p.key)}
            className={`px-3 py-1.5 rounded-lg text-body-sm font-medium transition-colors ${
              days === p.key
                ? 'bg-brand-500/10 text-brand-400 border border-brand-500/20'
                : 'bg-surface-2 text-text-tertiary hover:text-text-secondary border border-line-DEFAULT'
            }`}
          >
            {p.label}
          </button>
        ))}
      </div>

      {/* Summary stats */}
      <motion.div variants={staggerItem} className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        {[
          { label: 'Requests', value: fmt(a.total_requests) },
          { label: 'Total Tokens', value: fmt(a.total_tokens) },
          { label: 'Total Cost', value: `$${a.total_cost.toFixed(4)}` },
          { label: 'Avg Latency', value: `${a.avg_latency.toFixed(0)}ms` },
        ].map((s) => (
          <Card key={s.label} padding="sm">
            <p className="text-caption text-text-tertiary">{s.label}</p>
            <p className="text-body-lg font-display text-text-primary mt-1">{s.value}</p>
          </Card>
        ))}
      </motion.div>

      {/* Token usage chart */}
      {daily && daily.length > 0 && (
        <motion.div variants={staggerItem}>
          <Card>
            <h3 className="text-body-lg font-medium text-text-primary mb-4">Token Usage</h3>
            <ResponsiveContainer width="100%" height={280}>
              <AreaChart data={daily}>
                <defs>
                  <linearGradient id="uIn" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="#10b981" stopOpacity={0.3} />
                    <stop offset="100%" stopColor="#10b981" stopOpacity={0} />
                  </linearGradient>
                  <linearGradient id="uOut" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="#3b82f6" stopOpacity={0.3} />
                    <stop offset="100%" stopColor="#3b82f6" stopOpacity={0} />
                  </linearGradient>
                </defs>
                <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.04)" />
                <XAxis dataKey="day" tick={{ fontSize: 11, fill: '#63636e' }} tickFormatter={(v: string) => v.slice(5)} />
                <YAxis tick={{ fontSize: 11, fill: '#63636e' }} tickFormatter={fmt} />
                <Tooltip
                  contentStyle={{ background: '#16171f', border: '1px solid rgba(255,255,255,0.06)', borderRadius: 8, fontSize: 12 }}
                  labelStyle={{ color: '#a0a0ab' }}
                />
                <Area type="monotone" dataKey="prompt_tokens" name="Input" stroke="#10b981" fill="url(#uIn)" strokeWidth={2} />
                <Area type="monotone" dataKey="completion_tokens" name="Output" stroke="#3b82f6" fill="url(#uOut)" strokeWidth={2} />
              </AreaChart>
            </ResponsiveContainer>
          </Card>
        </motion.div>
      )}

      {/* Cost by model */}
      {a.by_model.length > 0 && (
        <motion.div variants={staggerItem}>
          <Card>
            <h3 className="text-body-lg font-medium text-text-primary mb-4">Cost by Model</h3>
            <ResponsiveContainer width="100%" height={Math.max(180, a.by_model.length * 44)}>
              <BarChart data={a.by_model} layout="vertical" margin={{ left: 80 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.04)" horizontal={false} />
                <XAxis type="number" tick={{ fontSize: 11, fill: '#63636e' }} tickFormatter={(v: number) => `$${v.toFixed(4)}`} />
                <YAxis dataKey="model_id" type="category" tick={{ fontSize: 11, fill: '#a0a0ab' }} width={80} />
                <Tooltip
                  contentStyle={{ background: '#16171f', border: '1px solid rgba(255,255,255,0.06)', borderRadius: 8, fontSize: 12 }}
                  formatter={(v: number) => [`$${v.toFixed(6)}`, 'Cost']}
                />
                <Bar dataKey="cost" fill="#10b981" radius={[0, 4, 4, 0]} barSize={20} />
              </BarChart>
            </ResponsiveContainer>
          </Card>
        </motion.div>
      )}

      {/* Cache performance */}
      <motion.div variants={staggerItem}>
        <Card>
          <h3 className="text-body-lg font-medium text-text-primary mb-3">Cache Performance</h3>
          <div className="flex items-center gap-4">
            <div className="flex-1 h-3 bg-surface-2 rounded-full overflow-hidden">
              <div
                className="h-full bg-brand-500 rounded-full transition-all"
                style={{ width: `${(a.cache_hit_rate * 100).toFixed(1)}%` }}
              />
            </div>
            <span className="text-body-sm font-medium text-text-primary min-w-[52px] text-right">
              {(a.cache_hit_rate * 100).toFixed(1)}%
            </span>
          </div>
          <p className="text-caption text-text-tertiary mt-2">
            Cache hits receive 80% discount on input tokens
          </p>
        </Card>
      </motion.div>
    </motion.div>
  )
}
