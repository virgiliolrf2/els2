import { forwardRef, useId, InputHTMLAttributes } from 'react'
import { Check } from 'lucide-react'

interface InputProps extends InputHTMLAttributes<HTMLInputElement> {
  label?: string
  hint?: string
  error?: string
  icon?: React.ReactNode
  success?: boolean
  showCount?: boolean
}

const Input = forwardRef<HTMLInputElement, InputProps>(
  ({ label, hint, error, icon, success, showCount, className = '', required, maxLength, value, id: externalId, ...props }, ref) => {
    const autoId = useId()
    const inputId = externalId || autoId
    const errorId = error ? `${inputId}-error` : undefined
    const hintId = hint && !error ? `${inputId}-hint` : undefined
    const currentLength = typeof value === 'string' ? value.length : 0
    const borderColor = error
      ? 'border-status-error/50 focus:ring-status-error/20'
      : success
        ? 'border-brand-500/50 focus:ring-brand-500/20'
        : 'border-line-DEFAULT focus:ring-brand-500/20 focus:border-brand-500/50'

    return (
      <div className="space-y-1.5">
        {label && (
          <label htmlFor={inputId} className="block text-caption font-medium text-text-secondary tracking-wide uppercase">
            {label}
            {required && <span className="text-status-error ml-0.5" aria-hidden="true">*</span>}
          </label>
        )}
        <div className="relative">
          {icon && (
            <div className="absolute inset-y-0 left-0 pl-3 flex items-center pointer-events-none text-text-tertiary">
              {icon}
            </div>
          )}
          <input
            ref={ref}
            id={inputId}
            aria-invalid={error ? true : undefined}
            aria-describedby={errorId || hintId || undefined}
            className={`
              w-full rounded-lg border bg-surface-1 px-4 py-2.5 text-body text-text-primary
              placeholder:text-text-tertiary
              focus:outline-none focus:ring-2 focus:shadow-glow-sm
              disabled:opacity-50 disabled:bg-surface-2
              transition-all duration-200
              ${icon ? 'pl-10' : ''}
              ${success ? 'pr-10' : ''}
              ${borderColor}
              ${className}
            `}
            required={required}
            maxLength={maxLength}
            value={value}
            {...props}
          />
          {success && !error && (
            <div className="absolute inset-y-0 right-0 pr-3 flex items-center pointer-events-none text-brand-400">
              <Check className="w-4 h-4" />
            </div>
          )}
        </div>
        <div className="flex items-center justify-between">
          <div>
            {hint && !error && <p id={hintId} className="text-xs text-text-tertiary">{hint}</p>}
            {error && <p id={errorId} className="text-xs text-status-error" role="alert">{error}</p>}
          </div>
          {showCount && maxLength && (
            <p className={`text-xs ${currentLength >= maxLength ? 'text-status-error' : 'text-text-tertiary'}`}>
              {currentLength}/{maxLength}
            </p>
          )}
        </div>
      </div>
    )
  },
)

Input.displayName = 'Input'
export default Input
