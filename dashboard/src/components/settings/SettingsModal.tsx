import { useEffect, useRef, useCallback } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import {
  X,
  Settings,
  User,
  Shield,
  CreditCard,
  BarChart3,
  Webhook,
  Cloud,
  Key,
} from 'lucide-react'
import { useUIStore, type SettingsTab } from '@/store/ui'
import { useTranslation } from '@/i18n/translations'
import GeneralTab from './tabs/GeneralTab'
import AccountTab from './tabs/AccountTab'
import PrivacyTab from './tabs/PrivacyTab'
import BillingTab from './tabs/BillingTab'
import UsageTab from './tabs/UsageTab'
import ConnectorsTab from './tabs/ConnectorsTab'
import CloudAccountsTab from './tabs/CloudAccountsTab'
import ApiKeysTab from './tabs/ApiKeysTab'

const TAB_ICONS: Record<SettingsTab, typeof Settings> = {
  general: Settings,
  account: User,
  privacy: Shield,
  billing: CreditCard,
  usage: BarChart3,
  connectors: Webhook,
  'cloud-accounts': Cloud,
  'api-keys': Key,
}

const TAB_IDS: SettingsTab[] = ['general', 'account', 'privacy', 'billing', 'usage', 'connectors', 'cloud-accounts', 'api-keys']

const TAB_PANELS: Record<SettingsTab, React.FC> = {
  general: GeneralTab,
  account: AccountTab,
  privacy: PrivacyTab,
  billing: BillingTab,
  usage: UsageTab,
  connectors: ConnectorsTab,
  'cloud-accounts': CloudAccountsTab,
  'api-keys': ApiKeysTab,
}

export default function SettingsModal() {
  const open = useUIStore((s) => s.settingsOpen)
  const activeTab = useUIStore((s) => s.settingsTab)
  const closeSettings = useUIStore((s) => s.closeSettings)
  const setSettingsTab = useUIStore((s) => s.setSettingsTab)
  const t = useTranslation()

  const dialogRef = useRef<HTMLDivElement>(null)

  // Map tab IDs to their translated labels
  const tabLabels: Record<SettingsTab, string> = {
    general: t.settings.tabs.general,
    account: t.settings.tabs.account,
    privacy: t.settings.tabs.privacy,
    billing: t.settings.tabs.billing,
    usage: t.settings.tabs.usage,
    connectors: t.settings.tabs.connectors,
    'cloud-accounts': t.settings.tabs.cloudAccounts,
    'api-keys': t.settings.tabs.apiKeys,
  }

  // Escape key
  useEffect(() => {
    if (!open) return
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') closeSettings()
    }
    window.addEventListener('keydown', handleKey)
    return () => window.removeEventListener('keydown', handleKey)
  }, [open, closeSettings])

  // Body scroll lock
  useEffect(() => {
    if (!open) return
    const prev = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => { document.body.style.overflow = prev }
  }, [open])

  // Focus trap
  const handleKeyDown = useCallback((e: React.KeyboardEvent) => {
    if (e.key !== 'Tab' || !dialogRef.current) return
    const focusable = dialogRef.current.querySelectorAll<HTMLElement>(
      'a[href], button:not([disabled]), textarea, input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])',
    )
    if (focusable.length === 0) return
    const first = focusable[0]
    const last = focusable[focusable.length - 1]
    if (e.shiftKey) {
      if (document.activeElement === first) { e.preventDefault(); last.focus() }
    } else {
      if (document.activeElement === last) { e.preventDefault(); first.focus() }
    }
  }, [])

  const ActivePanel = TAB_PANELS[activeTab]

  return (
    <AnimatePresence>
      {open && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 sm:p-6" role="dialog" aria-modal="true" aria-labelledby="settings-title">
          {/* Backdrop */}
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            className="absolute inset-0 bg-black/60 backdrop-blur-sm"
            onClick={closeSettings}
          />

          {/* Modal panel */}
          <motion.div
            initial={{ opacity: 0, scale: 0.95, y: 10 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            exit={{ opacity: 0, scale: 0.95, y: 10 }}
            transition={{ duration: 0.2 }}
            ref={dialogRef}
            className="relative bg-gray-900 rounded-2xl shadow-elevated w-full max-w-4xl flex overflow-hidden max-h-[85vh] border border-gray-700/50"
            onKeyDown={handleKeyDown}
          >
            {/* Left sidebar tabs */}
            <div className="w-52 shrink-0 border-r border-gray-700/50 bg-gray-800/50 py-4 flex flex-col max-sm:hidden">
              <h2 id="settings-title" className="px-5 pb-3 text-sm font-semibold text-white">{t.settings.title}</h2>
              <nav className="flex-1 px-3 space-y-0.5 overflow-y-auto">
                {TAB_IDS.map((id) => {
                  const Icon = TAB_ICONS[id]
                  return (
                    <button
                      key={id}
                      onClick={() => setSettingsTab(id)}
                      className={`w-full flex items-center gap-3 px-3 py-2 rounded-lg text-sm font-medium transition-colors text-left ${activeTab === id
                          ? 'bg-brand-500/15 text-brand-400'
                          : 'text-gray-400 hover:text-white hover:bg-gray-700/50'
                        }`}
                    >
                      <Icon className="w-4 h-4 shrink-0" />
                      {tabLabels[id]}
                    </button>
                  )
                })}
              </nav>
            </div>

            {/* Mobile tab bar */}
            <div className="hidden max-sm:block border-b border-gray-700/50 shrink-0">
              <div className="flex px-3 py-2 gap-1 overflow-x-auto">
                {TAB_IDS.map((id) => {
                  const Icon = TAB_ICONS[id]
                  return (
                    <button
                      key={id}
                      onClick={() => setSettingsTab(id)}
                      className={`flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs font-medium whitespace-nowrap transition-colors ${activeTab === id
                          ? 'bg-brand-500/15 text-brand-400'
                          : 'text-gray-400 hover:bg-gray-700/50'
                        }`}
                    >
                      <Icon className="w-3.5 h-3.5" />
                      {tabLabels[id]}
                    </button>
                  )
                })}
              </div>
            </div>

            {/* Right content area */}
            <div className="flex-1 flex flex-col min-w-0">
              {/* Header */}
              <div className="flex items-center justify-between px-6 py-4 border-b border-gray-700/50 shrink-0">
                <h2 className="text-lg font-semibold text-white">
                  {tabLabels[activeTab]}
                </h2>
                <button
                  onClick={closeSettings}
                  className="p-1.5 rounded-lg text-gray-400 hover:text-white hover:bg-gray-700/50 transition-colors"
                >
                  <X className="w-5 h-5" />
                </button>
              </div>

              {/* Scrollable content */}
              <div className="flex-1 overflow-y-auto p-6">
                <ActivePanel />
              </div>
            </div>
          </motion.div>
        </div>
      )}
    </AnimatePresence>
  )
}
