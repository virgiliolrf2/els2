import { forwardRef, useState, useEffect, useRef, useCallback } from 'react'
import { Search, X } from 'lucide-react'

interface SearchInputProps {
  value: string
  onChange: (value: string) => void
  placeholder?: string
  debounce?: number
  className?: string
}

const SearchInput = forwardRef<HTMLInputElement, SearchInputProps>(
  ({ value, onChange, placeholder = 'Search...', debounce = 300, className = '' }, ref) => {
    const [internal, setInternal] = useState(value)
    const timerRef = useRef<ReturnType<typeof setTimeout>>()

    // Sync internal state when the controlled value changes externally
    useEffect(() => {
      setInternal(value)
    }, [value])

    const debouncedOnChange = useCallback(
      (next: string) => {
        if (timerRef.current) clearTimeout(timerRef.current)
        timerRef.current = setTimeout(() => onChange(next), debounce)
      },
      [onChange, debounce],
    )

    // Cleanup on unmount
    useEffect(() => {
      return () => {
        if (timerRef.current) clearTimeout(timerRef.current)
      }
    }, [])

    function handleChange(next: string) {
      setInternal(next)
      debouncedOnChange(next)
    }

    function handleClear() {
      setInternal('')
      if (timerRef.current) clearTimeout(timerRef.current)
      onChange('')
    }

    return (
      <div className={`relative ${className}`}>
        <div className="absolute inset-y-0 left-0 pl-3 flex items-center pointer-events-none text-text-tertiary">
          <Search className="w-4 h-4" />
        </div>
        <input
          ref={ref}
          type="text"
          value={internal}
          onChange={(e) => handleChange(e.target.value)}
          placeholder={placeholder}
          className={`
            w-full rounded-lg border border-line-DEFAULT bg-surface-1 pl-10 pr-9 py-2.5 text-body text-text-primary
            placeholder:text-text-tertiary
            focus:outline-none focus:ring-2 focus:ring-brand-500/20 focus:border-brand-500/50 focus:shadow-glow-sm
            disabled:opacity-50 disabled:bg-surface-2
            transition-all duration-200
          `}
        />
        {internal && (
          <button
            type="button"
            onClick={handleClear}
            className="absolute inset-y-0 right-0 pr-3 flex items-center text-text-tertiary hover:text-text-secondary transition-colors"
          >
            <X className="w-4 h-4" />
          </button>
        )}
      </div>
    )
  },
)

SearchInput.displayName = 'SearchInput'
export default SearchInput
