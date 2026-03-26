import { forwardRef, useState, useRef, KeyboardEvent, useEffect } from 'react'
import { X } from 'lucide-react'

interface TagEditorProps {
  tags: string[]
  onChange: (tags: string[]) => void
  label?: string
  placeholder?: string
  suggestions?: string[]
  className?: string
}

const TagEditor = forwardRef<HTMLDivElement, TagEditorProps>(
  ({ tags, onChange, label, placeholder = 'Add tag...', suggestions = [], className = '' }, ref) => {
    const [input, setInput] = useState('')
    const [showSuggestions, setShowSuggestions] = useState(false)
    const [highlightedIndex, setHighlightedIndex] = useState(-1)
    const inputRef = useRef<HTMLInputElement>(null)
    const containerRef = useRef<HTMLDivElement>(null)

    const filtered = suggestions.filter(
      (s) =>
        s.toLowerCase().includes(input.toLowerCase()) &&
        !tags.includes(s) &&
        input.length > 0,
    )

    useEffect(() => {
      setHighlightedIndex(-1)
    }, [input])

    useEffect(() => {
      function handleClickOutside(e: MouseEvent) {
        if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
          setShowSuggestions(false)
        }
      }
      document.addEventListener('mousedown', handleClickOutside)
      return () => document.removeEventListener('mousedown', handleClickOutside)
    }, [])

    function addTag(tag: string) {
      const trimmed = tag.trim().toLowerCase()
      if (trimmed && !tags.includes(trimmed)) {
        onChange([...tags, trimmed])
      }
      setInput('')
      setShowSuggestions(false)
    }

    function removeTag(tag: string) {
      onChange(tags.filter((t) => t !== tag))
    }

    function handleKeyDown(e: KeyboardEvent<HTMLInputElement>) {
      if (e.key === 'Enter' || e.key === ',') {
        e.preventDefault()
        if (highlightedIndex >= 0 && filtered[highlightedIndex]) {
          addTag(filtered[highlightedIndex])
        } else if (input.trim()) {
          addTag(input)
        }
      } else if (e.key === 'Backspace' && input === '' && tags.length > 0) {
        removeTag(tags[tags.length - 1])
      } else if (e.key === 'ArrowDown') {
        e.preventDefault()
        setHighlightedIndex((prev) => Math.min(prev + 1, filtered.length - 1))
      } else if (e.key === 'ArrowUp') {
        e.preventDefault()
        setHighlightedIndex((prev) => Math.max(prev - 1, 0))
      } else if (e.key === 'Escape') {
        setShowSuggestions(false)
      }
    }

    return (
      <div ref={ref} className={`space-y-1.5 ${className}`}>
        {label && (
          <label className="block text-sm font-medium text-gray-300">{label}</label>
        )}
        <div ref={containerRef} className="relative">
          <div
            className={`
              flex flex-wrap items-center gap-1.5 w-full rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-sm
              focus-within:ring-2 focus-within:ring-brand-500 focus-within:border-transparent
              transition-shadow duration-200
            `}
            onClick={() => inputRef.current?.focus()}
          >
            {tags.map((tag) => (
              <span
                key={tag}
                className="inline-flex items-center gap-1 bg-brand-50 text-brand-700 rounded-full px-2.5 py-0.5 text-xs font-medium"
              >
                {tag}
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation()
                    removeTag(tag)
                  }}
                  className="inline-flex items-center justify-center w-3.5 h-3.5 rounded-full hover:bg-brand-200/60 transition-colors"
                >
                  <X className="w-2.5 h-2.5" />
                </button>
              </span>
            ))}
            <input
              ref={inputRef}
              type="text"
              value={input}
              onChange={(e) => {
                setInput(e.target.value)
                setShowSuggestions(true)
              }}
              onFocus={() => setShowSuggestions(true)}
              onKeyDown={handleKeyDown}
              placeholder={tags.length === 0 ? placeholder : ''}
              className="flex-1 min-w-[80px] outline-none bg-transparent text-sm placeholder:text-gray-400 py-0.5"
            />
          </div>

          {showSuggestions && filtered.length > 0 && (
            <div className="absolute z-20 mt-1 w-full rounded-xl border border-white/10 bg-surface-2 shadow-lg py-1 max-h-48 overflow-y-auto">
              {filtered.map((suggestion, idx) => (
                <button
                  key={suggestion}
                  type="button"
                  onMouseDown={(e) => {
                    e.preventDefault()
                    addTag(suggestion)
                  }}
                  onMouseEnter={() => setHighlightedIndex(idx)}
                  className={`
                    w-full text-left px-3 py-1.5 text-sm transition-colors
                    ${idx === highlightedIndex ? 'bg-brand-500/10 text-brand-400' : 'text-gray-300 hover:bg-white/[0.06]'}
                  `}
                >
                  {suggestion}
                </button>
              ))}
            </div>
          )}
        </div>
      </div>
    )
  },
)

TagEditor.displayName = 'TagEditor'
export default TagEditor
