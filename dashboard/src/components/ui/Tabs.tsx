import { ReactNode } from 'react'
import { motion } from 'framer-motion'
import { springDefault } from '@/lib/motion'

interface Tab {
  key: string
  label: string
  icon?: ReactNode
  count?: number
}

interface TabsProps {
  tabs: Tab[]
  activeTab: string
  onChange: (key: string) => void
  className?: string
}

export default function Tabs({ tabs, activeTab, onChange, className = '' }: TabsProps) {
  return (
    <div className={`flex gap-1 p-1 rounded-lg bg-surface-1 border border-line-DEFAULT ${className}`}>
      <nav className="flex gap-1 w-full" aria-label="Tabs">
        {tabs.map((tab) => {
          const isActive = tab.key === activeTab

          return (
            <button
              key={tab.key}
              type="button"
              role="tab"
              aria-selected={isActive}
              onClick={() => onChange(tab.key)}
              className={`
                relative inline-flex items-center justify-center gap-2 px-4 py-2 text-body-sm font-medium
                rounded-md transition-colors duration-200 whitespace-nowrap flex-1
                ${
                  isActive
                    ? 'text-text-primary'
                    : 'text-text-tertiary hover:text-text-secondary'
                }
              `}
            >
              {isActive && (
                <motion.div
                  layoutId="tab-active"
                  className="absolute inset-0 bg-surface-4 rounded-md shadow-glass"
                  transition={springDefault}
                />
              )}
              {tab.icon && (
                <span className={`relative z-10 flex-shrink-0 ${isActive ? 'text-brand-400' : 'text-text-tertiary'}`}>
                  {tab.icon}
                </span>
              )}
              <span className="relative z-10">{tab.label}</span>
              {tab.count !== undefined && (
                <span
                  className={`
                    relative z-10 inline-flex items-center justify-center min-w-[20px] h-5 px-1.5 rounded-full text-micro font-medium
                    ${isActive ? 'bg-brand-500/10 text-brand-400' : 'bg-surface-4 text-text-tertiary'}
                  `}
                >
                  {tab.count}
                </span>
              )}
            </button>
          )
        })}
      </nav>
    </div>
  )
}
