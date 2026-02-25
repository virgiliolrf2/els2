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
      ? 'border-red-300 focus:ring-red-500'
      : success
        ? 'border-emerald-300 focus:ring-emerald-500'
        : 'border-gray-200 focus:ring-brand-500'

    return (
      <div className="space-y-1.5">
        {label && (
          <label htmlFor={inputId} className="block text-sm font-medium text-gray-700">
            {label}
            {required && <span className="text-red-500 ml-0.5" aria-hidden="true">*</span>}
          </label>
        )}
        <div className="relative">
          {icon && (
            <div className="absolute inset-y-0 left-0 pl-3 flex items-center pointer-events-none text-gray-400">
              {icon}
            </div>
          )}
          <input
            ref={ref}
            id={inputId}
            aria-invalid={error ? true : undefined}
            aria-describedby={errorId || hintId || undefined}
            className={`
              w-full rounded-xl border bg-white px-4 py-2.5 text-sm
              placeholder:text-gray-400
              focus:outline-none focus:ring-2 focus:border-transparent
              disabled:opacity-50 disabled:bg-gray-50
              transition-colors duration-200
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
            <div className="absolute inset-y-0 right-0 pr-3 flex items-center pointer-events-none text-emerald-500">
              <Check className="w-4 h-4" />
            </div>
          )}
        </div>
        <div className="flex items-center justify-between">
          <div>
            {hint && !error && <p id={hintId} className="text-xs text-gray-500">{hint}</p>}
            {error && <p id={errorId} className="text-xs text-red-500" role="alert">{error}</p>}
          </div>
          {showCount && maxLength && (
            <p className={`text-xs ${currentLength >= maxLength ? 'text-red-500' : 'text-gray-400'}`}>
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
