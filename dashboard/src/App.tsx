import { lazy, Suspense } from 'react'
import { Routes, Route, Navigate } from 'react-router-dom'
import { AnimatePresence } from 'framer-motion'
import { useAuthStore } from '@/store/auth'
import { useThemeEffect } from '@/hooks/useThemeEffect'
import Sidebar from '@/components/layout/Sidebar'
import TopBar from '@/components/layout/TopBar'
import SettingsModal from '@/components/settings/SettingsModal'
import ErrorBoundary from '@/components/ErrorBoundary'
import ToastContainer from '@/components/ui/ToastContainer'
import ChatBubble from '@/components/chat/ChatBubble'
import { SkeletonHero, SkeletonStatsRow } from '@/components/ui/Skeleton'
import Login from '@/pages/Login'

/* ── Lazy-loaded pages ────────────────────────────────────────────── */
const Dashboard = lazy(() => import('@/pages/Dashboard'))
const Train = lazy(() => import('@/pages/Train'))
const Jobs = lazy(() => import('@/pages/Jobs'))
const JobDetail = lazy(() => import('@/pages/JobDetail'))
const Models = lazy(() => import('@/pages/Models'))
const Playground = lazy(() => import('@/pages/Playground'))
const ModelDetail = lazy(() => import('@/pages/ModelDetail'))
const Datasets = lazy(() => import('@/pages/Datasets'))
const Billing = lazy(() => import('@/pages/Billing'))
const Experiments = lazy(() => import('@/pages/Experiments'))
const Tuning = lazy(() => import('@/pages/Tuning'))
const Monitoring = lazy(() => import('@/pages/Monitoring'))
const Pipelines = lazy(() => import('@/pages/Pipelines'))
const ABTesting = lazy(() => import('@/pages/ABTesting'))
const Fairness = lazy(() => import('@/pages/Fairness'))
const ApiHub = lazy(() => import('@/pages/ApiHub'))
const NotFound = lazy(() => import('@/pages/NotFound'))

function PageFallback() {
  return (
    <div className="space-y-6 animate-in fade-in duration-300">
      <SkeletonHero />
      <SkeletonStatsRow count={3} />
    </div>
  )
}

function ProtectedLayout() {
  return (
    <>
      <a href="#main-content" className="sr-only focus:not-sr-only focus:absolute focus:z-50 focus:top-2 focus:left-2 focus:px-4 focus:py-2 focus:bg-brand-600 focus:text-white focus:rounded-lg focus:text-sm focus:font-medium">
        Skip to main content
      </a>
      <div className="flex h-screen">
        <Sidebar />
        <div className="flex flex-col flex-1 min-h-0">
          <TopBar />
          <main id="main-content" className="flex-1 overflow-y-auto p-6 lg:p-8 bg-mesh">
            <ErrorBoundary>
              <Suspense fallback={<PageFallback />}>
                <AnimatePresence mode="wait">
                  <Routes>
                    <Route path="/" element={<Dashboard />} />
                    <Route path="/train" element={<Train />} />
                    <Route path="/jobs" element={<Jobs />} />
                    <Route path="/jobs/:id" element={<JobDetail />} />
                    <Route path="/models" element={<Models />} />
                    <Route path="/models/playground" element={<Playground />} />
                    <Route path="/models/:id" element={<ModelDetail />} />
                    <Route path="/datasets" element={<Datasets />} />
                    <Route path="/experiments" element={<Experiments />} />
                    <Route path="/tuning" element={<Tuning />} />
                    <Route path="/monitoring" element={<Monitoring />} />
                    <Route path="/pipelines" element={<Pipelines />} />
                    <Route path="/ab-testing" element={<ABTesting />} />
                    <Route path="/fairness" element={<Fairness />} />
                    <Route path="/api" element={<ApiHub />} />
                    <Route path="/billing" element={<Billing />} />
                    {/* Removed routes redirect to their new homes */}
                    <Route path="/registry" element={<Navigate to="/models" replace />} />
                    {/* /api-keys now handled inline in Settings > API Keys tab */}
                    <Route path="*" element={<NotFound />} />
                  </Routes>
                </AnimatePresence>
              </Suspense>
            </ErrorBoundary>
          </main>
        </div>
      </div>
      <SettingsModal />
      <ToastContainer />
      <ChatBubble />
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
