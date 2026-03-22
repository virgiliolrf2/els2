import Button from './Button'

interface EmptyStateProps {
  icon: React.ReactNode
  title: string
  description: string
  action?: { label: string; onClick: () => void }
  secondaryAction?: { label: string; onClick: () => void }
}

export default function EmptyState({ icon, title, description, action, secondaryAction }: EmptyStateProps) {
  return (
    <div role="status" className="flex flex-col items-center justify-center py-20 px-6 text-center">
      <div className="w-16 h-16 rounded-2xl bg-surface-4 flex items-center justify-center text-text-tertiary mb-4">
        {icon}
      </div>
      <h3 className="text-display-sm font-display text-text-primary mb-1">{title}</h3>
      <p className="text-body text-text-tertiary max-w-sm mb-6">{description}</p>
      <div className="flex items-center gap-3">
        {secondaryAction && (
          <Button variant="ghost" onClick={secondaryAction.onClick}>{secondaryAction.label}</Button>
        )}
        {action && (
          <Button onClick={action.onClick}>{action.label}</Button>
        )}
      </div>
    </div>
  )
}
