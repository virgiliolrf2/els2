import { Loader2 } from 'lucide-react'

interface SpinnerProps {
  size?: 'sm' | 'md' | 'lg'
  className?: string
}

const sizes = {
  sm: 'w-4 h-4',
  md: 'w-6 h-6',
  lg: 'w-8 h-8',
}

export default function Spinner({ size = 'md', className = '' }: SpinnerProps) {
  return (
    <div role="status" className={`relative ${sizes[size]} ${className}`}>
      <Loader2 className={`animate-spin ${sizes[size]} text-brand-500`} />
      <div className="absolute inset-0 animate-ping opacity-20">
        <Loader2 className={`${sizes[size]} text-cyan-500`} />
      </div>
      <span className="sr-only">Loading...</span>
    </div>
  )
}
