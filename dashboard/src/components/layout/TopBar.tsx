import { useState, useRef, useEffect } from 'react'
import { useAuthStore } from '@/store/auth'
import { useUIStore } from '@/store/ui'
import { Settings, Wallet, Bell, Menu, CheckCheck, Inbox } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import Breadcrumbs from './Breadcrumbs'
import { useNotifications, useMarkRead, useMarkAllRead } from '@/api/notifications'

function timeAgo(ts: number): string {
  const seconds = Math.floor((Date.now() - ts) / 1000)
  if (seconds < 60) return 'just now'
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) return `${minutes}m ago`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours}h ago`
  const days = Math.floor(hours / 24)
  return `${days}d ago`
}

export default function TopBar() {
  const { user } = useAuthStore()
  const navigate = useNavigate()
  const openSettings = useUIStore((s) => s.openSettings)
  const toggleSidebar = useUIStore((s) => s.toggleSidebar)

  const [notifOpen, setNotifOpen] = useState(false)
  const notifRef = useRef<HTMLDivElement>(null)
  const { data: notifications } = useNotifications()
  const markRead = useMarkRead()
  const markAllRead = useMarkAllRead()

  const unreadCount = notifications?.filter((n) => !n.read).length ?? 0

  // Close dropdown on outside click or Escape
  useEffect(() => {
    function handleClick(e: MouseEvent) {
      if (notifRef.current && !notifRef.current.contains(e.target as Node)) {
        setNotifOpen(false)
      }
    }
    function handleKey(e: KeyboardEvent) {
      if (e.key === 'Escape') setNotifOpen(false)
    }
    if (notifOpen) {
      document.addEventListener('mousedown', handleClick)
      document.addEventListener('keydown', handleKey)
    }
    return () => {
      document.removeEventListener('mousedown', handleClick)
      document.removeEventListener('keydown', handleKey)
    }
  }, [notifOpen])

  return (
    <header aria-label="Top bar" className="relative z-30 h-16 flex items-center justify-between px-6 lg:px-8 border-b border-gray-100 bg-white/80 backdrop-blur-md shrink-0">
      <div className="flex items-center gap-3">
        {/* Mobile hamburger */}
        <button
          onClick={toggleSidebar}
          className="p-2 rounded-xl text-gray-500 hover:text-gray-700 hover:bg-gray-100 transition-colors lg:hidden"
          aria-label="Toggle navigation"
        >
          <Menu className="w-5 h-5" />
        </button>
        <Breadcrumbs />
      </div>

      <div className="flex items-center gap-3">
        {/* Notifications — dropdown panel */}
        <div ref={notifRef} className="relative">
          <button
            onClick={() => setNotifOpen((v) => !v)}
            className="relative p-2 rounded-xl text-gray-500 hover:text-gray-700 hover:bg-gray-100 transition-colors"
            aria-label="Notifications"
            aria-expanded={notifOpen}
            aria-haspopup="true"
          >
            <Bell className="w-5 h-5" />
            {unreadCount > 0 && (
              <span className="absolute top-1 right-1 w-2 h-2 rounded-full bg-brand-500 ring-2 ring-white" />
            )}
          </button>

          {notifOpen && (
            <div className="absolute right-0 top-full mt-2 w-80 max-h-[28rem] rounded-xl border border-gray-200 bg-white shadow-elevated z-[100] flex flex-col">
              {/* Header */}
              <div className="flex items-center justify-between px-4 py-3 border-b border-gray-100 shrink-0">
                <span className="text-sm font-semibold text-gray-900">Notifications</span>
                {unreadCount > 0 && (
                  <span className="text-xs font-medium text-brand-600 bg-brand-50 px-2 py-0.5 rounded-full">
                    {unreadCount} new
                  </span>
                )}
              </div>

              {/* Content */}
              <div className="flex-1 overflow-y-auto">
                {(!notifications || notifications.length === 0) ? (
                  <div className="flex flex-col items-center justify-center py-12 text-center px-4">
                    <Inbox className="w-10 h-10 text-gray-300 mb-3" />
                    <p className="text-sm font-medium text-gray-500">All caught up!</p>
                    <p className="text-xs text-gray-400 mt-1">Notifications from your jobs will appear here.</p>
                  </div>
                ) : (
                  <div className="divide-y divide-gray-100">
                    {notifications.map((n) => (
                      <div
                        key={n.id}
                        className={`px-4 py-3 transition-colors cursor-pointer ${
                          n.read
                            ? 'bg-transparent hover:bg-gray-50'
                            : 'bg-brand-50/30 hover:bg-brand-50/50'
                        }`}
                        onClick={() => {
                          if (!n.read) markRead.mutate(n.id)
                        }}
                      >
                        <div className="flex items-start justify-between gap-2">
                          <p className="text-sm font-medium text-gray-900 leading-snug">{n.title}</p>
                          {!n.read && (
                            <span className="mt-1.5 w-2 h-2 rounded-full bg-brand-500 shrink-0" />
                          )}
                        </div>
                        <p className="text-xs text-gray-500 mt-0.5 line-clamp-2">{n.message}</p>
                        <p className="text-[10px] text-gray-400 mt-1">
                          {timeAgo(n.created_at)}
                        </p>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* Footer — mark all read */}
              {notifications && notifications.length > 0 && unreadCount > 0 && (
                <div className="border-t border-gray-100 px-4 py-2 shrink-0">
                  <button
                    onClick={() => markAllRead.mutate()}
                    className="flex items-center gap-1.5 text-xs font-medium text-brand-600 hover:text-brand-700 transition-colors w-full justify-center py-1"
                  >
                    <CheckCheck className="w-3.5 h-3.5" />
                    Mark all as read
                  </button>
                </div>
              )}
            </div>
          )}
        </div>

        {/* Credits */}
        <button
          onClick={() => navigate('/billing')}
          className="flex items-center gap-2 px-3 py-1.5 rounded-xl bg-brand-50 hover:bg-brand-100 border border-brand-200/30 transition-all duration-200 group"
        >
          <Wallet className="w-4 h-4 text-brand-500" />
          <span className="text-sm font-semibold font-mono text-brand-600">
            {user?.balance?.toFixed(2) ?? '0.00'}
          </span>
          <span className="text-xs text-brand-500/70 group-hover:text-brand-600 transition-colors">credits</span>
        </button>

        {/* Settings */}
        <button
          onClick={() => openSettings('general')}
          className="p-2 rounded-xl text-gray-500 hover:text-gray-700 hover:bg-gray-100 transition-colors"
          aria-label="Settings"
        >
          <Settings className="w-5 h-5" />
        </button>
      </div>
    </header>
  )
}
