import { useState } from 'react'
import {
  LayoutDashboard, Key, Box, BarChart3, DollarSign, FileText,
} from 'lucide-react'
import PageShell from '@/components/layout/PageShell'
import Tabs from '@/components/ui/Tabs'
import OverviewTab from '@/components/api/OverviewTab'
import ModelCatalogTab from '@/components/api/ModelCatalogTab'
import UsageTab from '@/components/api/UsageTab'
import PricingTab from '@/components/api/PricingTab'
import KeysTab from '@/components/api/KeysTab'
import DocsTab from '@/components/api/DocsTab'

const tabs = [
  { key: 'overview', label: 'Overview',  icon: <LayoutDashboard size={16} /> },
  { key: 'models',   label: 'Models',    icon: <Box size={16} /> },
  { key: 'usage',    label: 'Usage',     icon: <BarChart3 size={16} /> },
  { key: 'pricing',  label: 'Pricing',   icon: <DollarSign size={16} /> },
  { key: 'keys',     label: 'API Keys',  icon: <Key size={16} /> },
  { key: 'docs',     label: 'Docs',      icon: <FileText size={16} /> },
]

const panels: Record<string, React.FC> = {
  overview: OverviewTab,
  models: ModelCatalogTab,
  usage: UsageTab,
  pricing: PricingTab,
  keys: KeysTab,
  docs: DocsTab,
}

export default function ApiHub() {
  const [activeTab, setActiveTab] = useState('overview')
  const Panel = panels[activeTab] ?? OverviewTab

  return (
    <PageShell title="API" subtitle="Deploy, monitor, and scale inference">
      <Tabs tabs={tabs} activeTab={activeTab} onChange={setActiveTab} className="mb-8" />
      <Panel />
    </PageShell>
  )
}
