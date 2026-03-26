import { NavLink, useNavigate, useLocation } from 'react-router-dom'
import { motion, AnimatePresence } from 'framer-motion'
import { useEffect } from 'react'
import {
  LayoutDashboard,
  Sparkles,
  ListTodo,
  Box,
  Database,
  CreditCard,
  Settings,
  LogOut,
  Crown,
  ChevronUp,
  ChevronRight,
  FlaskConical,
  SlidersHorizontal,
  Activity,
  Workflow,
  GitMerge,
  Scale,
  Plug,
  X,
  type LucideIcon,
} from 'lucide-react'
import ElysiumLogo from '@/components/ui/ElysiumLogo'
import { useAuthStore } from '@/store/auth'
import { useUIStore } from '@/store/ui'
import { useTranslation } from '@/i18n/translations'

interface NavItem {
  to: string
  icon: LucideIcon
  label: string
}

interface NavGroup {
  id: string
  label?: string
  items: NavItem[]
}

const navGroups: NavGroup[] = [
  {
    id: 'standalone-top',
    items: [
      { to: '/', icon: LayoutDashboard, label: 'Dashboard' },
    ],
  },
  {
    id: 'develop',
    label: 'Develop',
    items: [
      { to: '/train', icon: Sparkles, label: 'Train' },
      { to: '/jobs', icon: ListTodo, label: 'Jobs' },
      { to: '/datasets', icon: Database, label: 'Datasets' },
      { to: '/models', icon: Box, label: 'Models' },
      { to: '/models/playground', icon: FlaskConical, label: 'Test Studio' },
    ],
  },
  {
    id: 'optimize',
    label: 'Optimize',
    items: [
      { to: '/experiments', icon: FlaskConical, label: 'Experiments' },
      { to: '/tuning', icon: SlidersHorizontal, label: 'Tuning' },
      { to: '/pipelines', icon: Workflow, label: 'Pipelines' },
    ],
  },
  {
    id: 'operate',
    label: 'Operate',
    items: [
      { to: '/monitoring', icon: Activity, label: 'Monitoring' },
      { to: '/ab-testing', icon: GitMerge, label: 'A/B Testing' },
      { to: '/fairness', icon: Scale, label: 'Fairness' },
    ],
  },
  {
    id: 'standalone-bottom',
    items: [
      { to: '/api', icon: Plug, label: 'API Hub' },
      { to: '/billing', icon: CreditCard, label: 'Billing' },
    ],
  },
]

function SidebarContent() {
  const user = useAuthStore((s) => s.user)
  const logout = useAuthStore((s) => s.logout)
  const navigate = useNavigate()
  const location = useLocation()
  const t = useTranslation()
  const displayName = user?.email?.split('@')[0] ?? 'User'
  const initial = displayName.charAt(0).toUpperCase()

  const openSettings = useUIStore((s) => s.openSettings)
  const userPopoverOpen = useUIStore((s) => s.userPopoverOpen)
  const toggleUserPopover = useUIStore((s) => s.toggleUserPopover)
  const closeUserPopover = useUIStore((s) => s.closeUserPopover)
  const closeSidebar = useUIStore((s) => s.closeSidebar)
  const collapsedGroups = useUIStore((s) => s.collapsedGroups)
  const toggleGroup = useUIStore((s) => s.toggleGroup)

  // Close popover on route change
  useEffect(() => {
    closeUserPopover()
  }, [location.pathname, closeUserPopover])

  const handleLogout = () => {
    closeUserPopover()
    logout()
    navigate('/login')
  }

  // Auto-expand group containing active route
  const isGroupActive = (group: NavGroup) =>
    group.items.some((item) =>
      item.to === '/'
        ? location.pathname === '/'
        : location.pathname.startsWith(item.to),
    )

  return (
    <>
      {/* Subtle ambient glow at top */}
      <div className="absolute top-0 left-1/2 -translate-x-1/2 w-32 h-32 bg-brand-500/5 rounded-full blur-3xl pointer-events-none" />

      {/* Logo */}
      <div className="h-16 flex items-center justify-between px-6 border-b border-white/[0.06] relative">
        <div className="flex items-center gap-2.5">
          <ElysiumLogo size={32} />
          <span className="text-lg font-display font-semibold tracking-tight text-gradient">
            Elysium
          </span>
        </div>
        {/* Close button for mobile */}
        <button
          onClick={closeSidebar}
          className="p-1.5 rounded-lg text-gray-400 hover:text-white hover:bg-white/[0.06] transition-colors lg:hidden"
          aria-label="Close navigation"
        >
          <X className="w-5 h-5" />
        </button>
      </div>

      {/* Navigation */}
      <nav aria-label="Main navigation" className="flex-1 px-3 py-4 space-y-1 overflow-y-auto relative">
        {navGroups.map((group) => {
          const hasLabel = !!group.label
          const isCollapsed = hasLabel && collapsedGroups.has(group.id) && !isGroupActive(group)

          return (
            <div key={group.id}>
              {/* Section header */}
              {hasLabel && (
                <button
                  onClick={() => toggleGroup(group.id)}
                  className="w-full flex items-center justify-between px-3 pt-4 pb-1.5 group"
                >
                  <span className="text-[10px] font-bold text-gray-400 uppercase tracking-[0.12em]">
                    {group.label}
                  </span>
                  <ChevronRight
                    className={`w-3 h-3 text-gray-300 transition-transform duration-200 group-hover:text-gray-400 ${
                      isCollapsed ? '' : 'rotate-90'
                    }`}
                  />
                </button>
              )}

              {/* Items */}
              <AnimatePresence initial={false}>
                {!isCollapsed && (
                  <motion.div
                    initial={{ height: 0, opacity: 0 }}
                    animate={{ height: 'auto', opacity: 1 }}
                    exit={{ height: 0, opacity: 0 }}
                    transition={{ duration: 0.2, ease: [0.25, 0.1, 0.25, 1] }}
                    className="overflow-hidden"
                  >
                    <div className="space-y-0.5">
                      {group.items.map((item) => (
                        <NavLink
                          key={item.to}
                          to={item.to}
                          end={item.to === '/'}
                          onClick={closeSidebar}
                          className={({ isActive }) =>
                            `flex items-center gap-3 px-3 py-2.5 rounded-xl text-sm font-medium transition-all duration-200 relative ${
                              isActive
                                ? 'text-white'
                                : 'text-gray-400 hover:text-white hover:bg-white/[0.06]'
                            }`
                          }
                        >
                          {({ isActive }) => (
                            <>
                              {isActive && (
                                <motion.div
                                  layoutId="sidebar-active"
                                  className="absolute inset-0 bg-brand-gradient rounded-xl shadow-brand-sm"
                                  transition={{ type: 'spring', stiffness: 350, damping: 30 }}
                                />
                              )}
                              <item.icon className="w-5 h-5 relative z-10" />
                              <span className="relative z-10">{item.label}</span>
                            </>
                          )}
                        </NavLink>
                      ))}
                    </div>
                  </motion.div>
                )}
              </AnimatePresence>
            </div>
          )
        })}
      </nav>

      {/* Bottom user section */}
      <div className="px-4 py-4 border-t border-white/[0.06] relative">
        <button
          onClick={toggleUserPopover}
          className="w-full flex items-center gap-3 px-2 py-1.5 rounded-xl hover:bg-white/[0.06] transition-colors"
        >
          <div className="w-8 h-8 rounded-full bg-brand-gradient flex items-center justify-center shrink-0 shadow-brand-sm">
            <span className="text-xs font-semibold text-white">{initial}</span>
          </div>
          <div className="flex-1 min-w-0 text-left">
            <p className="text-sm font-medium text-white truncate">{displayName}</p>
            <p className="text-xs text-gray-400 truncate capitalize">{user?.plan ?? 'free'}</p>
          </div>
          <ChevronUp
            className={`w-4 h-4 text-gray-400 transition-transform duration-200 ${
              userPopoverOpen ? '' : 'rotate-180'
            }`}
          />
        </button>

        {/* User Popover */}
        <AnimatePresence>
          {userPopoverOpen && (
            <>
              {/* Invisible backdrop */}
              <div className="fixed inset-0 z-40" onClick={closeUserPopover} />

              <motion.div
                initial={{ opacity: 0, y: 8, scale: 0.95 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={{ opacity: 0, y: 8, scale: 0.95 }}
                transition={{ duration: 0.15 }}
                className="absolute bottom-full left-4 right-4 mb-2 z-50 glass rounded-xl shadow-glass-elevated border border-white/[0.06] overflow-hidden"
              >
                {/* User info header */}
                <div className="px-4 py-3 border-b border-white/[0.06]">
                  <div className="flex items-center gap-3">
                    <div className="w-10 h-10 rounded-full bg-brand-gradient flex items-center justify-center shrink-0 shadow-brand-sm">
                      <span className="text-sm font-semibold text-white">{initial}</span>
                    </div>
                    <div className="min-w-0 flex-1">
                      <p className="text-sm font-semibold text-white truncate">{displayName}</p>
                      <p className="text-xs text-gray-400 truncate">{user?.email}</p>
                    </div>
                  </div>
                </div>

                {/* Menu items */}
                <div className="py-1">
                  <button
                    onClick={() => {
                      closeUserPopover()
                      openSettings('general')
                    }}
                    className="w-full flex items-center gap-3 px-4 py-2.5 text-sm text-gray-300 hover:bg-white/[0.06] transition-colors"
                  >
                    <Settings className="w-4 h-4 text-gray-400" />
                    {t.sidebar.settings}
                  </button>

                  {(user?.plan === 'free' || !user?.plan) && (
                    <button
                      onClick={() => {
                        closeUserPopover()
                        openSettings('billing')
                      }}
                      className="w-full flex items-center gap-3 px-4 py-2.5 text-sm text-brand-400 hover:bg-white/[0.06] transition-colors"
                    >
                      <Crown className="w-4 h-4" />
                      {t.sidebar.upgrade}
                    </button>
                  )}
                </div>

                <div className="border-t border-white/[0.06]">
                  <button
                    onClick={handleLogout}
                    className="w-full flex items-center gap-3 px-4 py-2.5 text-sm text-red-400 hover:bg-white/[0.06] transition-colors"
                  >
                    <LogOut className="w-4 h-4" />
                    {t.sidebar.logout}
                  </button>
                </div>
              </motion.div>
            </>
          )}
        </AnimatePresence>
      </div>
    </>
  )
}

export default function Sidebar() {
  const sidebarOpen = useUIStore((s) => s.sidebarOpen)
  const closeSidebar = useUIStore((s) => s.closeSidebar)

  return (
    <>
      {/* Desktop sidebar — always visible on lg+ */}
      <aside className="hidden lg:flex w-64 h-screen flex-col glass border-r border-white/[0.06] shrink-0 relative overflow-hidden">
        <SidebarContent />
      </aside>

      {/* Mobile sidebar — overlay with backdrop */}
      <AnimatePresence>
        {sidebarOpen && (
          <>
            <motion.div
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              className="fixed inset-0 z-40 bg-black/40 backdrop-blur-sm lg:hidden"
              onClick={closeSidebar}
            />
            <motion.aside
              initial={{ x: -280 }}
              animate={{ x: 0 }}
              exit={{ x: -280 }}
              transition={{ duration: 0.25, ease: [0.25, 0.1, 0.25, 1] }}
              className="fixed inset-y-0 left-0 z-50 w-64 flex flex-col glass border-r border-white/[0.06] overflow-hidden lg:hidden"
            >
              <SidebarContent />
            </motion.aside>
          </>
        )}
      </AnimatePresence>
    </>
  )
}
