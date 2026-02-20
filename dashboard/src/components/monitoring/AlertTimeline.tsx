import { AlertTriangle } from 'lucide-react'
import Button from '@/components/ui/Button'
import type { MonitorAlert } from '@/api/monitoring'

const SEVERITY_DOT: Record<string, string> = {
  critical: 'bg-red-500',
  warning: 'bg-amber-500',
  info: 'bg-blue-500',
}

interface AlertTimelineProps {
  alerts: MonitorAlert[]
  onDismiss: (id: number) => void
  onDismissAll?: () => void
}

export default function AlertTimeline({ alerts, onDismiss, onDismissAll }: AlertTimelineProps) {
  if (alerts.length === 0) {
    return (
      <div className="text-center py-8">
        <p className="text-sm text-gray-400">No alerts</p>
      </div>
    )
  }

  return (
    <div className="space-y-0">
      {alerts.map((alert, i) => (
        <div key={alert.id} className="flex gap-3 relative">
          {/* Vertical line */}
          {i < alerts.length - 1 && (
            <div className="absolute left-[7px] top-5 bottom-0 w-0.5 bg-gray-200" />
          )}

          {/* Dot */}
          <div className={`w-3.5 h-3.5 rounded-full shrink-0 mt-1 border-2 border-white ${SEVERITY_DOT[alert.severity] || SEVERITY_DOT.info}`} />

          {/* Content */}
          <div className="flex-1 min-w-0 pb-4">
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <p className="text-xs font-medium text-gray-900 truncate">{alert.message}</p>
                <p className="text-[10px] text-gray-400 mt-0.5">
                  {new Date((alert.created_at || 0) * 1000).toLocaleTimeString()}
                  {' '}&middot;{' '}{alert.alert_type}
                </p>
              </div>
              <button
                onClick={() => onDismiss(alert.id)}
                className="text-[10px] text-gray-400 hover:text-gray-600 shrink-0"
              >
                Dismiss
              </button>
            </div>
          </div>
        </div>
      ))}

      {onDismissAll && alerts.length > 1 && (
        <div className="pt-2">
          <Button size="sm" variant="ghost" onClick={onDismissAll} icon={<AlertTriangle className="w-3 h-3" />}>
            Dismiss All
          </Button>
        </div>
      )}
    </div>
  )
}
