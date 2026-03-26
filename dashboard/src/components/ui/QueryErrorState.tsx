import { AlertTriangle, RefreshCw } from 'lucide-react'
import Button from './Button'

interface QueryErrorStateProps {
  error: Error | null
  onRetry?: () => void
  compact?: boolean
}

export default function QueryErrorState({ error, onRetry, compact = false }: QueryErrorStateProps) {
  if (compact) {
    return (
      <div className="flex items-center gap-3 p-4 rounded-xl bg-red-500/10 border border-red-200/50">
        <AlertTriangle className="w-4 h-4 text-red-500 shrink-0" />
        <p className="text-sm text-red-700 flex-1">{error?.message || 'Something went wrong'}</p>
        {onRetry && (
          <Button size="sm" variant="ghost" icon={<RefreshCw className="w-3.5 h-3.5" />} onClick={onRetry}>
            Retry
          </Button>
        )}
      </div>
    )
  }

  return (
    <div className="flex flex-col items-center justify-center py-16 px-4 text-center">
      <div className="w-14 h-14 rounded-2xl bg-red-500/10 flex items-center justify-center mb-4">
        <AlertTriangle className="w-7 h-7 text-red-500" />
      </div>
      <h3 className="text-lg font-display font-semibold text-white mb-1">
        Failed to load data
      </h3>
      <p className="text-sm text-gray-500 max-w-sm mb-6">
        {error?.message || 'An unexpected error occurred. Please try again.'}
      </p>
      {onRetry && (
        <Button variant="secondary" icon={<RefreshCw className="w-4 h-4" />} onClick={onRetry}>
          Try Again
        </Button>
      )}
    </div>
  )
}
