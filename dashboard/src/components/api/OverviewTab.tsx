import { motion } from 'framer-motion'
import { useNavigate } from 'react-router-dom'
import {
  DollarSign, Zap, Box, Clock, Activity, Key, FileText, FlaskConical,
} from 'lucide-react'
import {
  AreaChart, Area, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer,
} from 'recharts'
import Card from '@/components/ui/Card'
import Badge from '@/components/ui/Badge'
import Button from '@/components/ui/Button'
import Spinner from '@/components/ui/Spinner'
import { staggerContainer, staggerItem } from '@/lib/motion'
import { useApiOverview, useUsageDaily } from '@/api/api-commercial'

function StatCard({ icon: Icon, label, value, sub, color = 'text-brand-400' }: {
  icon: React.ElementType; label: string; value: string; sub?: string; color?: string
}) {
  return (
    <Card>
      <div className="flex items-start justify-between">
        <div>
          <p className="text-body-sm text-text-tertiary mb-1">{label}</p>
          <p className="text-display-sm font-display text-text-primary">{value}</p>
          {sub && <p className="text-caption text-text-tertiary mt-1">{sub}</p>}
        </div>
        <div className={`p-2.5 rounded-xl bg-surface-3 ${color}`}>
          <Icon size={20} />
        </div>
      </div>
    </Card>
  )
}

function fmt(n: number): string {
  if (n >= 1_000_000_000) return `${(n / 1_000_000_000).toFixed(1)}B`
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`
  return n.toFixed(0)
}

export default function OverviewTab() {
  const { data: overview, isLoading } = useApiOverview()
  const { data: daily } = useUsageDaily(30)
  const navigate = useNavigate()

  if (isLoading) return <div className="flex justify-center py-20"><Spinner /></div>

  const o = overview ?? {
    total_spend_30d: 0, total_tokens_30d: 0, total_requests_30d: 0,
    avg_latency: 0, requests_today: 0, active_models: 0,
    cache_hit_rate: 0, rate_limit: { plan: 'free', limit_per_minute: 10 }, mesh_healthy: false,
  }

  return (
    <motion.div variants={staggerContainer} initial="hidden" animate="visible" className="space-y-8">
      {/* Stat cards */}
      <motion.div variants={staggerItem} className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <StatCard icon={DollarSign} label="Spend (30d)" value={`$${o.total_spend_30d.toFixed(4)}`} sub={`${fmt(o.total_requests_30d)} requests`} />
        <StatCard icon={Zap} label="Tokens (30d)" value={fmt(o.total_tokens_30d)} sub={`${fmt(o.requests_today)} today`} color="text-status-info" />
        <StatCard icon={Box} label="Active Models" value={String(o.active_models)} sub={o.mesh_healthy ? 'Mesh healthy' : 'No workers'} color="text-status-warning" />
        <StatCard icon={Clock} label="Avg Latency" value={`${o.avg_latency.toFixed(0)}ms`} sub={`Cache hit ${(o.cache_hit_rate * 100).toFixed(1)}%`} color="text-brand-300" />
      </motion.div>

      {/* Usage chart */}
      {daily && daily.length > 0 && (
        <motion.div variants={staggerItem}>
          <Card>
            <h3 className="text-body-lg font-medium text-text-primary mb-4">Daily Token Usage</h3>
            <ResponsiveContainer width="100%" height={260}>
              <AreaChart data={daily}>
                <defs>
                  <linearGradient id="tokIn" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="#10b981" stopOpacity={0.3} />
                    <stop offset="100%" stopColor="#10b981" stopOpacity={0} />
                  </linearGradient>
                  <linearGradient id="tokOut" x1="0" y1="0" x2="0" y2="1">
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
                <Area type="monotone" dataKey="prompt_tokens" name="Input" stroke="#10b981" fill="url(#tokIn)" strokeWidth={2} />
                <Area type="monotone" dataKey="completion_tokens" name="Output" stroke="#3b82f6" fill="url(#tokOut)" strokeWidth={2} />
              </AreaChart>
            </ResponsiveContainer>
          </Card>
        </motion.div>
      )}

      {/* Quick actions + status */}
      <motion.div variants={staggerItem} className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <Card>
          <h3 className="text-body-lg font-medium text-text-primary mb-4">Quick Actions</h3>
          <div className="flex flex-wrap gap-3">
            <Button size="sm" onClick={() => navigate('/api', { state: { tab: 'keys' } })}>
              <Key size={14} className="mr-1.5" /> Create API Key
            </Button>
            <Button size="sm" variant="secondary" onClick={() => navigate('/api', { state: { tab: 'docs' } })}>
              <FileText size={14} className="mr-1.5" /> View Docs
            </Button>
            <Button size="sm" variant="secondary" onClick={() => navigate('/models/playground')}>
              <FlaskConical size={14} className="mr-1.5" /> Playground
            </Button>
          </div>
        </Card>

        <Card>
          <h3 className="text-body-lg font-medium text-text-primary mb-4">API Status</h3>
          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <span className="text-body-sm text-text-secondary">Mesh</span>
              <Badge variant={o.mesh_healthy ? 'success' : 'error'} dot pulse={o.mesh_healthy}>
                {o.mesh_healthy ? 'Healthy' : 'Offline'}
              </Badge>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-body-sm text-text-secondary">Plan</span>
              <Badge variant="info">{o.rate_limit.plan}</Badge>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-body-sm text-text-secondary">Rate Limit</span>
              <span className="text-body-sm text-text-primary">{o.rate_limit.limit_per_minute} req/min</span>
            </div>
          </div>
        </Card>
      </motion.div>
    </motion.div>
  )
}
