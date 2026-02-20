import { useEffect } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import {
  X,
  Settings,
  User,
  Shield,
  CreditCard,
  BarChart3,
  Webhook,
  Key,
} from 'lucide-react'
import { useUIStore, type SettingsTab } from '@/store/ui'
import GeneralTab from './tabs/GeneralTab'
import AccountTab from './tabs/AccountTab'
import PrivacyTab from './tabs/PrivacyTab'
import BillingTab from './tabs/BillingTab'
import UsageTab from './tabs/UsageTab'
import ConnectorsTab from './tabs/ConnectorsTab'
import ApiKeysTab from './tabs/ApiKeysTab'

const TAB_CONFIG: { id: SettingsTab; label: string; icon: typeof Settings }[] = [
  { id: 'general', label: 'Geral', icon: Settings },
  { id: 'account', label: 'Conta', icon: User },
  { id: 'privacy', label: 'Privacidade', icon: Shield },
  { id: 'billing', label: 'Cobranca', icon: CreditCard },
  { id: 'usage', label: 'Uso', icon: BarChart3 },
  { id: 'connectors', label: 'Conectores', icon: Webhook },
  { id: 'api-keys', label: 'API Keys', icon: Key },
]

const TAB_PANELS: Record<SettingsTab, React.FC> = {
  general: GeneralTab,
  account: AccountTab,
  privacy: PrivacyTab,
  billing: BillingTab,
  usage: UsageTab,
  connectors: ConnectorsTab,
  'api-keys': ApiKeysTab,
}

export default function SettingsModal() {
  const open = useUIStore((s) => s.settingsOpen)
  const activeTab = useUIStore((s) => s.settingsTab)
  const closeSettings = useUIStore((s) => s.closeSettings)
  const setSettingsTab = useUIStore((s) => s.setSettingsTab)

  // Escape key
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && open) closeSettings()
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [open, closeSettings])

  const ActivePanel = TAB_PANELS[activeTab]

  return (
    <AnimatePresence>
      {open && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 sm:p-6">
          {/* Backdrop */}
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            className="absolute inset-0 bg-black/20 backdrop-blur-sm"
            onClick={closeSettings}
          />

          {/* Modal panel */}
          <motion.div
            initial={{ opacity: 0, scale: 0.95, y: 10 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            exit={{ opacity: 0, scale: 0.95, y: 10 }}
            transition={{ duration: 0.2 }}
            className="relative bg-white rounded-2xl shadow-elevated w-full max-w-4xl flex overflow-hidden max-h-[85vh]"
          >
            {/* Left sidebar tabs */}
            <div className="w-52 shrink-0 border-r border-gray-100 bg-gray-50/50 py-4 flex flex-col max-sm:hidden">
              <h2 className="px-5 pb-3 text-sm font-semibold text-gray-900">Configuracoes</h2>
              <nav className="flex-1 px-3 space-y-0.5 overflow-y-auto">
                {TAB_CONFIG.map((tab) => (
                  <button
                    key={tab.id}
                    onClick={() => setSettingsTab(tab.id)}
                    className={`w-full flex items-center gap-3 px-3 py-2 rounded-lg text-sm font-medium transition-colors text-left ${
                      activeTab === tab.id
                        ? 'bg-brand-50 text-brand-600'
                        : 'text-gray-600 hover:text-gray-900 hover:bg-gray-100'
                    }`}
                  >
                    <tab.icon className="w-4 h-4 shrink-0" />
                    {tab.label}
                  </button>
                ))}
              </nav>
            </div>

            {/* Mobile tab bar */}
            <div className="hidden max-sm:block border-b border-gray-100 shrink-0">
              <div className="flex px-3 py-2 gap-1 overflow-x-auto">
                {TAB_CONFIG.map((tab) => (
                  <button
                    key={tab.id}
                    onClick={() => setSettingsTab(tab.id)}
                    className={`flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs font-medium whitespace-nowrap transition-colors ${
                      activeTab === tab.id
                        ? 'bg-brand-50 text-brand-600'
                        : 'text-gray-500 hover:bg-gray-100'
                    }`}
                  >
                    <tab.icon className="w-3.5 h-3.5" />
                    {tab.label}
                  </button>
                ))}
              </div>
            </div>

            {/* Right content area */}
            <div className="flex-1 flex flex-col min-w-0">
              {/* Header */}
              <div className="flex items-center justify-between px-6 py-4 border-b border-gray-100 shrink-0">
                <h2 className="text-lg font-semibold text-gray-900">
                  {TAB_CONFIG.find((t) => t.id === activeTab)?.label}
                </h2>
                <button
                  onClick={closeSettings}
                  className="p-1.5 rounded-lg text-gray-400 hover:text-gray-600 hover:bg-gray-100 transition-colors"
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
