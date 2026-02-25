import { useState, useMemo } from 'react'
import { useNavigate } from 'react-router-dom'
import { ListTodo, Search, Sparkles, ArrowUpDown } from 'lucide-react'
import PageShell from '@/components/layout/PageShell'
import Button from '@/components/ui/Button'
import Input from '@/components/ui/Input'
import { SkeletonList } from '@/components/ui/Skeleton'
import QueryErrorState from '@/components/ui/QueryErrorState'
import EmptyState from '@/components/ui/EmptyState'
import JobCard from '@/components/jobs/JobCard'
import { useJobs, useJobsSSE } from '@/api/jobs'

const FILTERS = ['All', 'Active', 'Completed', 'Failed'] as const
const SORT_OPTIONS = [
  { label: 'Newest first', value: 'date-desc' },
  { label: 'Oldest first', value: 'date-asc' },
  { label: 'Status', value: 'status' },
] as const

type SortOption = (typeof SORT_OPTIONS)[number]['value']

export default function Jobs() {
  const [filter, setFilter] = useState<string>('All')
  const [search, setSearch] = useState('')
  const [sort, setSort] = useState<SortOption>('date-desc')
  const { data: jobs, isLoading, isError, error, refetch } = useJobs()
  const navigate = useNavigate()
  useJobsSSE()

  const filtered = useMemo(() => {
    let list = jobs?.filter((j) => {
      if (filter === 'Active') return j.status === 'ACTIVE' || j.status === 'QUEUED' || j.status === 'PENDING'
      if (filter === 'Completed') return j.status === 'COMPLETED'
      if (filter === 'Failed') return j.status === 'FAILED' || j.status === 'CANCELLED'
      return true
    }).filter((j) => {
      if (!search) return true
      const q = search.toLowerCase()
      return (j.model ?? '').toLowerCase().includes(q) || (j.job_id ?? '').toLowerCase().includes(q) || (j.dataset ?? '').toLowerCase().includes(q)
    }) ?? []

    // Sort
    if (sort === 'date-desc') {
      list = [...list].sort((a, b) => (b.created_at ?? 0) - (a.created_at ?? 0))
    } else if (sort === 'date-asc') {
      list = [...list].sort((a, b) => (a.created_at ?? 0) - (b.created_at ?? 0))
    } else if (sort === 'status') {
      const order: Record<string, number> = { ACTIVE: 0, QUEUED: 1, PENDING: 2, COMPLETED: 3, FAILED: 4, CANCELLED: 5 }
      list = [...list].sort((a, b) => (order[a.status] ?? 9) - (order[b.status] ?? 9))
    }

    return list
  }, [jobs, filter, search, sort])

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
        <div className="flex items-center gap-2 flex-1 w-full sm:w-auto">
          <div className="flex-1 sm:w-64 sm:flex-none">
            <Input
              placeholder="Search jobs..."
              icon={<Search className="w-4 h-4" />}
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>
          <div className="relative">
            <select
              value={sort}
              onChange={(e) => setSort(e.target.value as SortOption)}
              className="appearance-none pl-8 pr-3 py-2 rounded-xl border border-gray-200 bg-white text-sm text-gray-700 focus:outline-none focus:ring-2 focus:ring-brand-500 focus:border-transparent cursor-pointer"
            >
              {SORT_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>{o.label}</option>
              ))}
            </select>
            <ArrowUpDown className="absolute left-2.5 top-1/2 -translate-y-1/2 w-3.5 h-3.5 text-gray-400 pointer-events-none" />
          </div>
        </div>
      </div>

      {/* Job list */}
      {isError ? (
        <QueryErrorState error={error} onRetry={refetch} />
      ) : isLoading ? (
        <SkeletonList rows={5} />
      ) : filtered.length === 0 ? (
        filter !== 'All' || search ? (
          <EmptyState
            icon={<Search className="w-8 h-8" />}
            title="No matching jobs"
            description="Try adjusting your filters or search query"
          />
        ) : (
          <EmptyState
            icon={<ListTodo className="w-8 h-8" />}
            title="No jobs yet"
            description="Start your first training to see it here"
            action={{ label: 'Start Training', onClick: () => navigate('/train') }}
          />
        )
      ) : (
        <>
          <p className="text-xs text-gray-400 mb-3">{filtered.length} job{filtered.length !== 1 ? 's' : ''}</p>
          <div className="space-y-2">
            {filtered.map((job) => (
              <JobCard key={job.job_id} job={job} />
            ))}
          </div>
        </>
      )}
    </PageShell>
  )
}
