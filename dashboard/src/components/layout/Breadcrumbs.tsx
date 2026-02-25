import { useLocation, Link } from 'react-router-dom'
import { ChevronRight, Home } from 'lucide-react'

const PATH_LABELS: Record<string, string> = {
  '': 'Dashboard',
  train: 'Train',
  jobs: 'Jobs',
  models: 'Models',
  datasets: 'Datasets',
  experiments: 'Experiments',
  tuning: 'Tuning',
  monitoring: 'Monitoring',
  pipelines: 'Pipelines',
  'ab-testing': 'A/B Testing',
  fairness: 'Fairness',
  billing: 'Billing',
}

export default function Breadcrumbs() {
  const { pathname } = useLocation()
  const segments = pathname.split('/').filter(Boolean)

  if (segments.length === 0) {
    return (
      <div className="flex items-center gap-1.5 text-sm text-gray-500">
        <Home className="w-4 h-4" />
        <span className="font-medium text-gray-700">Dashboard</span>
      </div>
    )
  }

  return (
    <nav aria-label="Breadcrumb" className="flex items-center gap-1.5 text-sm">
      <Link to="/" className="text-gray-400 hover:text-gray-600 transition-colors">
        <Home className="w-4 h-4" />
      </Link>
      {segments.map((seg, i) => {
        const path = '/' + segments.slice(0, i + 1).join('/')
        const label = PATH_LABELS[seg] || decodeURIComponent(seg)
        const isLast = i === segments.length - 1

        return (
          <div key={path} className="flex items-center gap-1.5">
            <ChevronRight className="w-3.5 h-3.5 text-gray-300" />
            {isLast ? (
              <span className="font-medium text-gray-700 truncate max-w-[200px]" aria-current="page">{label}</span>
            ) : (
              <Link to={path} className="text-gray-400 hover:text-gray-600 transition-colors truncate max-w-[200px]">
                {label}
              </Link>
            )}
          </div>
        )
      })}
    </nav>
  )
}
