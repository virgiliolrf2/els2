import { useNavigate } from 'react-router-dom'
import { motion } from 'framer-motion'
import {
  Sparkles,
  ListTodo,
  Wallet,
  Cpu,
  ArrowRight,
  Zap,
} from 'lucide-react'
import PageShell from '@/components/layout/PageShell'
import Card from '@/components/ui/Card'
import Button from '@/components/ui/Button'
import GlowEffect from '@/components/ui/GlowEffect'
import JobCard from '@/components/jobs/JobCard'
import { SkeletonStatsRow, SkeletonList } from '@/components/ui/Skeleton'
import QueryErrorState from '@/components/ui/QueryErrorState'
import { useAuthStore } from '@/store/auth'
import { useJobs } from '@/api/jobs'
import { useNetworkStats } from '@/api/account'
import { staggerContainer, staggerItem } from '@/lib/motion'

export default function Dashboard() {
  const user = useAuthStore((s) => s.user)
  const { data: jobs, isLoading, isError, error, refetch } = useJobs()
  const { data: netStats } = useNetworkStats()
  const navigate = useNavigate()

  const activeJobs = jobs?.filter((j) => j.status === 'ACTIVE' || j.status === 'QUEUED' || j.status === 'PENDING') ?? []
  const recentJobs = jobs?.slice(0, 5) ?? []

  // Time-based greeting
  const hour = new Date().getHours()
  const greeting = hour < 12 ? 'Good morning' : hour < 18 ? 'Good afternoon' : 'Good evening'

  return (
    <PageShell title={`${greeting}, ${user?.email?.split('@')[0] ?? 'there'}`} subtitle="Welcome back to Elysium">
      <div className="space-y-8">
        {/* Hero CTA — branded gradient */}
        <motion.div variants={staggerItem} initial="hidden" animate="visible">
          <Card
            padding="none"
            variant="ghost"
            className="overflow-hidden border-none cursor-pointer group"
            hover
            onClick={() => navigate('/train')}
          >
            <div className="relative bg-brand-gradient p-8 rounded-xl">
              <GlowEffect variant="brand" intensity="low" animate={false} />

              <div className="relative flex items-center justify-between">
                <div>
                  <div className="flex items-center gap-2 mb-2">
                    <Zap className="w-5 h-5 text-white/80" />
                    <span className="text-micro font-medium text-white/60 uppercase tracking-wider">Swarm Training</span>
                  </div>
                  <h2 className="text-display-lg font-display font-bold text-white mb-2">Train a Model</h2>
                  <p className="text-body-lg text-white/60 max-w-md">
                    One click to fine-tune or pre-train any AI. Pick a model, choose data, and let the swarm do the rest.
                  </p>
                </div>
                <Button
                  variant="secondary"
                  icon={<Sparkles className="w-4 h-4" />}
                  className="shrink-0"
                  onClick={() => navigate('/train')}
                >
                  Start Training
                </Button>
              </div>
            </div>
          </Card>
        </motion.div>

        {/* Stats row — staggered entrance */}
        <motion.div
          className="grid grid-cols-1 sm:grid-cols-3 gap-4"
          variants={staggerContainer}
          initial="hidden"
          animate="visible"
        >
          <motion.div variants={staggerItem}>
            <Card hover onClick={() => navigate('/jobs')}>
              <div className="flex items-center gap-4">
                <div className="w-11 h-11 rounded-xl bg-surface-3 flex items-center justify-center">
                  <ListTodo className="w-5 h-5 text-brand-400" />
                </div>
                <div>
                  <p className="text-display-sm font-display text-text-primary text-luminous">{activeJobs.length}</p>
                  <p className="text-body-sm text-text-tertiary">Active Jobs</p>
                </div>
              </div>
            </Card>
          </motion.div>

          <motion.div variants={staggerItem}>
            <Card hover onClick={() => navigate('/billing')}>
              <div className="flex items-center gap-4">
                <div className="w-11 h-11 rounded-xl bg-surface-3 flex items-center justify-center">
                  <Wallet className="w-5 h-5 text-brand-400" />
                </div>
                <div>
                  <p className="text-display-sm font-display text-text-primary text-luminous font-mono">
                    {user?.balance?.toFixed(2) ?? '0.00'}
                  </p>
                  <p className="text-body-sm text-text-tertiary">Credits</p>
                </div>
              </div>
            </Card>
          </motion.div>

          <motion.div variants={staggerItem}>
            <Card>
              <div className="flex items-center gap-4">
                <div className="w-11 h-11 rounded-xl bg-surface-3 flex items-center justify-center">
                  <Cpu className="w-5 h-5 text-cyan-400" />
                </div>
                <div>
                  <p className="text-display-sm font-display text-text-primary text-luminous">{netStats?.nodes_online ?? 0}</p>
                  <p className="text-body-sm text-text-tertiary">Nodes Online</p>
                </div>
              </div>
            </Card>
          </motion.div>
        </motion.div>

        {/* Recent jobs */}
        <div>
          <div className="flex items-center justify-between mb-4">
            <h2 className="text-display-sm font-display text-text-primary">Recent Jobs</h2>
            {jobs && jobs.length > 0 && (
              <button
                onClick={() => navigate('/jobs')}
                className="flex items-center gap-1 text-body-sm text-brand-400 hover:text-brand-300 font-medium transition-colors"
              >
                View all <ArrowRight className="w-4 h-4" />
              </button>
            )}
          </div>

          {isError ? (
            <QueryErrorState error={error} onRetry={refetch} />
          ) : isLoading ? (
            <SkeletonList rows={3} />
          ) : recentJobs.length === 0 ? (
            <Card className="text-center py-16">
              <Sparkles className="w-8 h-8 text-text-tertiary mx-auto mb-3" />
              <p className="text-text-secondary text-body-sm font-medium mb-1">No training jobs yet</p>
              <p className="text-text-tertiary text-caption">Start your first one and it will appear here.</p>
            </Card>
          ) : (
            <motion.div
              className="space-y-2"
              variants={staggerContainer}
              initial="hidden"
              animate="visible"
            >
              {recentJobs.map((job) => (
                <motion.div key={job.job_id} variants={staggerItem}>
                  <JobCard job={job} />
                </motion.div>
              ))}
            </motion.div>
          )}
        </div>
      </div>
    </PageShell>
  )
}
