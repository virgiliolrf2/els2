import { Component, type ErrorInfo, type ReactNode } from 'react'
import { AlertTriangle, Home, RefreshCw } from 'lucide-react'

interface Props {
  children: ReactNode
}

interface State {
  hasError: boolean
  error: Error | null
}

export default class ErrorBoundary extends Component<Props, State> {
  state: State = { hasError: false, error: null }

  static getDerivedStateFromError(error: Error): State {
    return { hasError: true, error }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('[ErrorBoundary]', error, info.componentStack)
  }

  render() {
    if (!this.state.hasError) return this.props.children

    return (
      <div className="flex items-center justify-center min-h-[60vh]">
        <div className="bg-surface-2 rounded-2xl shadow-card border border-white/[0.06] p-8 max-w-md w-full mx-4 text-center">
          <div className="mx-auto w-14 h-14 rounded-xl bg-red-500/10 flex items-center justify-center mb-5">
            <AlertTriangle className="w-7 h-7 text-red-500" />
          </div>
          <h1 className="text-xl font-display font-semibold text-white mb-2">
            Something went wrong
          </h1>
          <p className="text-sm text-gray-500 mb-6">
            An unexpected error occurred. Try reloading the page or go back to the dashboard.
          </p>
          {this.state.error && (
            <pre className="text-xs text-left text-red-400 bg-red-500/10 rounded-lg p-3 mb-6 overflow-auto max-h-32">
              {this.state.error.message}
            </pre>
          )}
          <div className="flex gap-3 justify-center">
            <a
              href="/"
              className="inline-flex items-center gap-2 px-4 py-2.5 bg-white/5 text-gray-300 border border-white/10 rounded-xl text-sm font-medium hover:bg-white/[0.06] transition-colors"
            >
              <Home className="w-4 h-4" />
              Go to Dashboard
            </a>
            <button
              onClick={() => window.location.reload()}
              className="inline-flex items-center gap-2 px-5 py-2.5 bg-brand-gradient text-white rounded-xl text-sm font-medium hover:brightness-110 transition-all"
            >
              <RefreshCw className="w-4 h-4" />
              Reload
            </button>
          </div>
        </div>
      </div>
    )
  }
}
