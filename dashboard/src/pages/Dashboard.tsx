import { useNavigate } from 'react-router-dom'
import { motion } from 'framer-motion'
import {
  Sparkles,
  ListTodo,
  Wallet,
  Cpu,
  CloudUpload,
  CreditCard,
  ArrowRight,
  Zap,
} from 'lucide-react'
import PageShell from '@/components/layout/PageShell'
import Card from '@/components/ui/Card'
import Button from '@/components/ui/Button'
import JobCard from '@/components/jobs/JobCard'
import { SkeletonStatsRow, SkeletonList } from '@/components/ui/Skeleton'
import QueryErrorState from '@/components/ui/QueryErrorState'
import { useAuthStore } from '@/store/auth'
import { useJobs } from '@/api/jobs'
import { useNetworkStats } from '@/api/account'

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
      {/* Hero CTA — branded gradient with swarm pattern */}
      <motion.div
        initial={{ opacity: 0, y: 10 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ delay: 0.1 }}
      >
        <Card
          padding="none"
          className="mb-8 overflow-hidden border-none cursor-pointer group"
          hover
          onClick={() => navigate('/train')}
        >
          <div className="relative bg-brand-gradient p-8">
            {/* Swarm dot pattern overlay */}
            <div className="absolute inset-0 bg-swarm opacity-30" />
            {/* Ambient glow */}
            <div className="absolute top-0 right-0 w-64 h-64 bg-cyan-400/20 rounded-full blur-[80px] pointer-events-none" />

            <div className="relative flex items-center justify-between">
              <div>
                <div className="flex items-center gap-2 mb-2">
                  <Zap className="w-5 h-5 text-white/80" />
                  <span className="text-sm font-medium text-white/70 uppercase tracking-wider">Swarm Training</span>
                </div>
                <h2 className="text-2xl font-display font-bold text-white mb-2">Train a Model</h2>
                <p className="text-white/70 text-sm max-w-md">
                  One click to fine-tune or pre-train any AI. Pick a model, choose data, and let the swarm do the rest.
                </p>
              </div>
              <Button
                variant="secondary"
                icon={<Sparkles className="w-4 h-4" />}
                className="shrink-0 group-hover:shadow-brand-md transition-shadow"
                onClick={() => navigate('/train')}
              >
                Start Training
              </Button>
            </div>
          </div>
        </Card>
      </motion.div>

      {/* Stats row */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 mb-8">
        <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.15 }}>
          <Card hover onClick={() => navigate('/jobs')}>
            <div className="flex items-center gap-4">
              <div className="w-11 h-11 rounded-xl bg-blue-50 flex items-center justify-center">
                <ListTodo className="w-5 h-5 text-blue-500" />
              </div>
              <div>
                <p className="text-2xl font-display font-semibold text-gray-900">{activeJobs.length}</p>
                <p className="text-sm text-gray-500">Active Jobs</p>
              </div>
            </div>
          </Card>
        </motion.div>

        <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.2 }}>
          <Card hover onClick={() => navigate('/billing')}>
            <div className="flex items-center gap-4">
              <div className="w-11 h-11 rounded-xl bg-brand-gradient-subtle flex items-center justify-center">
                <Wallet className="w-5 h-5 text-brand-500" />
              </div>
              <div>
                <p className="text-2xl font-display font-semibold text-gray-900 font-mono">
                  {user?.balance?.toFixed(2) ?? '0.00'}
                </p>
                <p className="text-sm text-gray-500">Credits</p>
              </div>
            </div>
          </Card>
        </motion.div>

        <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.25 }}>
          <Card>
            <div className="flex items-center gap-4">
              <div className="w-11 h-11 rounded-xl bg-amber-50 flex items-center justify-center">
                <Cpu className="w-5 h-5 text-amber-500" />
              </div>
              <div>
                <p className="text-2xl font-display font-semibold text-gray-900">{netStats?.nodes_online ?? 0}</p>
                <p className="text-sm text-gray-500">Nodes Online</p>
              </div>
            </div>
          </Card>
        </motion.div>
      </div>

      {/* Quick actions */}
      <div className="grid grid-cols-3 gap-3 mb-8">
        {[
          { label: 'New Training', icon: Sparkles, to: '/train', color: 'text-brand-500 bg-brand-50' },
          { label: 'Upload Dataset', icon: CloudUpload, to: '/datasets', color: 'text-cyan-500 bg-cyan-50' },
          { label: 'Buy Credits', icon: CreditCard, to: '/billing', color: 'text-amber-500 bg-amber-50' },
        ].map((a) => (
          <motion.button
            key={a.label}
            whileHover={{ scale: 1.02 }}
            whileTap={{ scale: 0.98 }}
            onClick={() => navigate(a.to)}
            className="flex items-center gap-3 p-4 bg-white rounded-xl border border-gray-100 hover:border-brand-200/50 hover:shadow-brand-sm transition-all duration-200"
          >
            <div className={`w-9 h-9 rounded-xl flex items-center justify-center ${a.color}`}>
              <a.icon className="w-4.5 h-4.5" />
            </div>
            <span className="text-sm font-medium text-gray-700">{a.label}</span>
          </motion.button>
        ))}
      </div>

      {/* Recent jobs */}
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-lg font-display font-semibold text-gray-900">Recent Jobs</h2>
        {jobs && jobs.length > 0 && (
          <button
            onClick={() => navigate('/jobs')}
            className="flex items-center gap-1 text-sm text-brand-500 hover:text-brand-600 font-medium transition-colors"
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
        <Card className="text-center py-12">
          <Sparkles className="w-8 h-8 text-gray-300 mx-auto mb-3" />
          <p className="text-gray-500 text-sm font-medium mb-1">No training jobs yet</p>
          <p className="text-gray-400 text-xs">Start your first one and it will appear here.</p>
        </Card>
      ) : (
        <div className="space-y-2">
          {recentJobs.map((job) => (
            <JobCard key={job.job_id} job={job} />
          ))}
        </div>
      )}
    </PageShell>
  )
}
