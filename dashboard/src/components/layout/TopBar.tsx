import { useAuthStore } from '@/store/auth'
import { useUIStore } from '@/store/ui'
import { Settings, Wallet } from 'lucide-react'
import { useNavigate } from 'react-router-dom'

export default function TopBar() {
  const { user } = useAuthStore()
  const navigate = useNavigate()
  const openSettings = useUIStore((s) => s.openSettings)

  return (
    <header className="h-16 flex items-center justify-between px-6 lg:px-8 border-b border-gray-100 bg-white/80 backdrop-blur-md shrink-0">
      <div />

      <div className="flex items-center gap-3">
        {/* Credits */}
        <button
          onClick={() => navigate('/billing')}
          className="flex items-center gap-2 px-3 py-1.5 rounded-xl bg-gray-50 hover:bg-gray-100 transition-colors"
        >
          <Wallet className="w-4 h-4 text-brand-500" />
          <span className="text-sm font-semibold text-gray-900">
            {user?.balance?.toFixed(2) ?? '0.00'}
          </span>
          <span className="text-xs text-gray-500">credits</span>
        </button>

        {/* Settings */}
        <button
          onClick={() => openSettings('general')}
          className="p-2 rounded-xl text-gray-500 hover:text-gray-700 hover:bg-gray-100 transition-colors"
        >
          <Settings className="w-5 h-5" />
        </button>
      </div>
    </header>
  )
}
