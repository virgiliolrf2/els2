import { Routes, Route, Navigate } from 'react-router-dom'
import { AnimatePresence } from 'framer-motion'
import { useAuthStore } from '@/store/auth'
import { useThemeEffect } from '@/hooks/useThemeEffect'
import Sidebar from '@/components/layout/Sidebar'
import TopBar from '@/components/layout/TopBar'
import SettingsModal from '@/components/settings/SettingsModal'
import Login from '@/pages/Login'
import Dashboard from '@/pages/Dashboard'
import Train from '@/pages/Train'
import Jobs from '@/pages/Jobs'
import JobDetail from '@/pages/JobDetail'
import Models from '@/pages/Models'
import Datasets from '@/pages/Datasets'
import Billing from '@/pages/Billing'
import Experiments from '@/pages/Experiments'
import Tuning from '@/pages/Tuning'
import Monitoring from '@/pages/Monitoring'
import Pipelines from '@/pages/Pipelines'
import ABTesting from '@/pages/ABTesting'
import Fairness from '@/pages/Fairness'

function ProtectedLayout() {
  return (
    <>
      <div className="flex h-screen overflow-hidden">
        <Sidebar />
        <div className="flex flex-col flex-1 overflow-hidden">
          <TopBar />
          <main className="flex-1 overflow-y-auto p-6 lg:p-8">
            <AnimatePresence mode="wait">
              <Routes>
                <Route path="/" element={<Dashboard />} />
                <Route path="/train" element={<Train />} />
                <Route path="/jobs" element={<Jobs />} />
                <Route path="/jobs/:id" element={<JobDetail />} />
                <Route path="/models" element={<Models />} />
                <Route path="/datasets" element={<Datasets />} />
                <Route path="/experiments" element={<Experiments />} />
                <Route path="/tuning" element={<Tuning />} />
                <Route path="/monitoring" element={<Monitoring />} />
                <Route path="/pipelines" element={<Pipelines />} />
                <Route path="/ab-testing" element={<ABTesting />} />
                <Route path="/fairness" element={<Fairness />} />
                <Route path="/billing" element={<Billing />} />
                {/* Removed routes redirect to their new homes */}
                <Route path="/registry" element={<Navigate to="/models" replace />} />
                <Route path="/api-keys" element={<Navigate to="/" replace />} />
              </Routes>
            </AnimatePresence>
          </main>
        </div>
      </div>
      <SettingsModal />
    </>
  )
}

export default function App() {
  const token = useAuthStore((s) => s.token)
  useThemeEffect()

  return (
    <Routes>
      <Route path="/login" element={token ? <Navigate to="/" /> : <Login />} />
      <Route path="/*" element={token ? <ProtectedLayout /> : <Navigate to="/login" />} />
    </Routes>
  )
}
