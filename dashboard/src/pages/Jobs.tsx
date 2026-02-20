import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ListTodo, Search, Sparkles } from 'lucide-react'
import PageShell from '@/components/layout/PageShell'
import Button from '@/components/ui/Button'
import Input from '@/components/ui/Input'
import Spinner from '@/components/ui/Spinner'
import EmptyState from '@/components/ui/EmptyState'
import JobCard from '@/components/jobs/JobCard'
import { useJobs } from '@/api/jobs'

const FILTERS = ['All', 'Active', 'Completed', 'Failed'] as const

export default function Jobs() {
  const [filter, setFilter] = useState<string>('All')
  const [search, setSearch] = useState('')
  const { data: jobs, isLoading } = useJobs()
  const navigate = useNavigate()

  const filtered = jobs?.filter((j) => {
    if (filter === 'Active') return j.status === 'ACTIVE' || j.status === 'QUEUED' || j.status === 'PENDING'
    if (filter === 'Completed') return j.status === 'COMPLETED'
    if (filter === 'Failed') return j.status === 'FAILED' || j.status === 'CANCELLED'
    return true
  }).filter((j) => {
    if (!search) return true
    const q = search.toLowerCase()
    return j.model.toLowerCase().includes(q) || j.job_id.toLowerCase().includes(q) || j.dataset.toLowerCase().includes(q)
  })

  return (
    <PageShell
      title="Jobs"
      subtitle="Monitor your training runs"
      action={
        <Button icon={<Sparkles className="w-4 h-4" />} onClick={() => navigate('/train')}>
          New Training
        </Button>
      }
    >
      {/* Filters */}
      <div className="flex flex-col sm:flex-row items-start sm:items-center gap-3 mb-6">
        <div className="flex gap-1 bg-gray-100 rounded-xl p-1">
          {FILTERS.map((f) => (
            <button
              key={f}
              onClick={() => setFilter(f)}
              className={`
                px-3 py-1.5 rounded-lg text-sm font-medium transition-colors
                ${filter === f ? 'bg-white text-gray-900 shadow-soft' : 'text-gray-500 hover:text-gray-700'}
              `}
            >
              {f}
            </button>
          ))}
        </div>
        <div className="w-full sm:w-64">
          <Input
            placeholder="Search jobs..."
            icon={<Search className="w-4 h-4" />}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>
      </div>

      {/* Job list */}
      {isLoading ? (
        <div className="flex justify-center py-16"><Spinner size="lg" /></div>
      ) : !filtered || filtered.length === 0 ? (
        <EmptyState
          icon={<ListTodo className="w-8 h-8" />}
          title="No jobs yet"
          description="Start your first training to see it here"
          action={{ label: 'Start Training', onClick: () => navigate('/train') }}
        />
      ) : (
        <div className="space-y-2">
          {filtered.map((job) => (
            <JobCard key={job.job_id} job={job} />
          ))}
        </div>
      )}
    </PageShell>
  )
}
