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
} from 'lucide-react'
import PageShell from '@/components/layout/PageShell'
import Card from '@/components/ui/Card'
import Button from '@/components/ui/Button'
import JobCard from '@/components/jobs/JobCard'
import Spinner from '@/components/ui/Spinner'
import { useAuthStore } from '@/store/auth'
import { useJobs } from '@/api/jobs'
import { useNetworkStats } from '@/api/account'

export default function Dashboard() {
  const user = useAuthStore((s) => s.user)
  const { data: jobs, isLoading } = useJobs()
  const { data: netStats } = useNetworkStats()
  const navigate = useNavigate()

  const activeJobs = jobs?.filter((j) => j.status === 'ACTIVE' || j.status === 'QUEUED' || j.status === 'PENDING') ?? []
  const recentJobs = jobs?.slice(0, 5) ?? []

  // Time-based greeting
  const hour = new Date().getHours()
  const greeting = hour < 12 ? 'Good morning' : hour < 18 ? 'Good afternoon' : 'Good evening'

  return (
    <PageShell title={`${greeting}, ${user?.email?.split('@')[0] ?? 'there'}`} subtitle="Welcome back to Elysium">
      {/* Hero CTA */}
      <motion.div
        initial={{ opacity: 0, y: 10 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ delay: 0.1 }}
      >
        <Card
          className="mb-8 bg-gradient-to-br from-brand-500 to-brand-700 border-none cursor-pointer"
          hover
          onClick={() => navigate('/train')}
        >
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-xl font-semibold text-white mb-1">Train a Model</h2>
              <p className="text-brand-200 text-sm">One click to fine-tune or pre-train any AI. Pick a model, choose data, train.</p>
            </div>
            <Button
              variant="secondary"
              icon={<Sparkles className="w-4 h-4" />}
              onClick={() => navigate('/train')}
            >
              Start Training
            </Button>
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
                <p className="text-2xl font-semibold text-gray-900">{activeJobs.length}</p>
                <p className="text-sm text-gray-500">Active Jobs</p>
              </div>
            </div>
          </Card>
        </motion.div>

        <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.2 }}>
          <Card hover onClick={() => navigate('/billing')}>
            <div className="flex items-center gap-4">
              <div className="w-11 h-11 rounded-xl bg-emerald-50 flex items-center justify-center">
                <Wallet className="w-5 h-5 text-emerald-500" />
              </div>
              <div>
                <p className="text-2xl font-semibold text-gray-900">{user?.balance?.toFixed(2) ?? '0.00'}</p>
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
                <p className="text-2xl font-semibold text-gray-900">{netStats?.nodes_online ?? 0}</p>
                <p className="text-sm text-gray-500">Nodes Online</p>
              </div>
            </div>
          </Card>
        </motion.div>
      </div>

      {/* Quick actions */}
      <div className="grid grid-cols-3 gap-3 mb-8">
        {[
          { label: 'New Training', icon: Sparkles, to: '/train', color: 'text-cyan-500 bg-cyan-50' },
          { label: 'Upload Dataset', icon: CloudUpload, to: '/datasets', color: 'text-emerald-500 bg-emerald-50' },
          { label: 'Buy Credits', icon: CreditCard, to: '/billing', color: 'text-amber-500 bg-amber-50' },
        ].map((a) => (
          <motion.button
            key={a.label}
            whileHover={{ scale: 1.02 }}
            whileTap={{ scale: 0.98 }}
            onClick={() => navigate(a.to)}
            className="flex items-center gap-3 p-4 bg-white rounded-xl border border-gray-100 hover:border-gray-200 hover:shadow-soft transition-all"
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
        <h2 className="text-lg font-semibold text-gray-900">Recent Jobs</h2>
        {jobs && jobs.length > 0 && (
          <button
            onClick={() => navigate('/jobs')}
            className="flex items-center gap-1 text-sm text-brand-500 hover:text-brand-600 font-medium"
          >
            View all <ArrowRight className="w-4 h-4" />
          </button>
        )}
      </div>

      {isLoading ? (
        <div className="flex justify-center py-8"><Spinner /></div>
      ) : recentJobs.length === 0 ? (
        <Card className="text-center py-12">
          <p className="text-gray-500 text-sm">No training jobs yet. Start your first one!</p>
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
