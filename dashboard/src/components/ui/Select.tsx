import { SelectHTMLAttributes, forwardRef } from 'react'

interface Option {
  value: string
  label: string
}

interface SelectProps extends SelectHTMLAttributes<HTMLSelectElement> {
  label?: string
  options: Option[]
  hint?: string
  error?: string
}

const Select = forwardRef<HTMLSelectElement, SelectProps>(
  ({ label, options, hint, error, className = '', required, ...props }, ref) => {
    return (
      <div className="space-y-1.5">
        {label && (
          <label className="block text-caption font-medium text-text-secondary tracking-wide uppercase">
            {label}
            {required && <span className="text-status-error ml-0.5">*</span>}
          </label>
        )}
        <select
          ref={ref}
          className={`
            w-full rounded-lg border bg-surface-1 px-4 py-2.5 text-body text-text-primary
            focus:outline-none focus:ring-2 focus:border-brand-500/50 focus:ring-brand-500/20 focus:shadow-glow-sm
            disabled:opacity-50 disabled:bg-surface-2
            transition-all duration-200
            ${error ? 'border-status-error/50 focus:ring-status-error/20' : 'border-line-DEFAULT'}
            ${className}
          `}
          required={required}
          {...props}
        >
          {options.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
        {hint && !error && <p className="text-xs text-text-tertiary">{hint}</p>}
        {error && <p className="text-xs text-status-error">{error}</p>}
      </div>
    )
  },
)

Select.displayName = 'Select'
export default Select
