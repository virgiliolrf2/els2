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
      <div className="flex items-center gap-1.5 text-body-sm text-text-tertiary">
        <Home className="w-4 h-4" />
        <span className="font-medium text-text-primary">Dashboard</span>
      </div>
    )
  }

  return (
    <nav aria-label="Breadcrumb" className="flex items-center gap-1.5 text-body-sm">
      <Link to="/" className="text-text-tertiary hover:text-text-secondary transition-colors">
        <Home className="w-4 h-4" />
      </Link>
      {segments.map((seg, i) => {
        const path = '/' + segments.slice(0, i + 1).join('/')
        const label = PATH_LABELS[seg] || decodeURIComponent(seg)
        const isLast = i === segments.length - 1

        return (
          <div key={path} className="flex items-center gap-1.5">
            <ChevronRight className="w-3.5 h-3.5 text-text-tertiary opacity-50" />
            {isLast ? (
              <span className="font-medium text-text-primary truncate max-w-[200px]" aria-current="page">{label}</span>
            ) : (
              <Link to={path} className="text-text-tertiary hover:text-text-secondary transition-colors truncate max-w-[200px]">
                {label}
              </Link>
            )}
          </div>
        )
      })}
    </nav>
  )
}
