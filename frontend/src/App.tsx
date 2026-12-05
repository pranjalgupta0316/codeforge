import { lazy, Suspense } from 'react'
import { Link, Route, Routes } from 'react-router-dom'
import { Loading } from './components/ui'
import { RequireAuth } from './hooks/useAuth'
import AppLayout from './layouts/AppLayout'
import Landing from './pages/Landing'
import { LoginPage, RegisterPage } from './pages/Auth'

const Dashboard = lazy(() => import('./pages/Dashboard'))
const Repositories = lazy(() => import('./pages/Repositories'))
const RepositoryOverview = lazy(() => import('./pages/RepositoryOverview'))
const RepositoryExplorer = lazy(() => import('./pages/RepositoryExplorer'))
const Tasks = lazy(() => import('./pages/Tasks'))
const PullRequests = lazy(() => import('./pages/PullRequests'))
const ReviewWorkspace = lazy(() => import('./pages/ReviewWorkspace'))
const Testing = lazy(() => import('./pages/Testing'))
const TestRunPage = lazy(() => import('./pages/TestRun'))
const RegressionPage = lazy(() => import('./pages/Regression'))
const Investigations = lazy(() => import('./pages/Investigations'))
const InvestigationPage = lazy(() => import('./pages/Investigation'))
const Analytics = lazy(() => import('./pages/Analytics'))
const Settings = lazy(() => import('./pages/Settings'))

function NotFound() {
  return (
    <div className="p-10 text-center">
      <h1 className="text-xl font-semibold">Page not found</h1>
      <Link to="/app" className="mt-3 inline-block text-brand-600 hover:underline">
        Go to dashboard
      </Link>
    </div>
  )
}

export default function App() {
  return (
    <Suspense fallback={<Loading />}>
      <Routes>
        <Route path="/" element={<Landing />} />
        <Route path="/login" element={<LoginPage />} />
        <Route path="/register" element={<RegisterPage />} />
        <Route
          path="/app"
          element={
            <RequireAuth>
              <AppLayout />
            </RequireAuth>
          }
        >
          <Route index element={<Dashboard />} />
          <Route path="repositories" element={<Repositories />} />
          <Route path="repositories/:repoId" element={<RepositoryOverview />} />
          <Route path="repositories/:repoId/explorer" element={<RepositoryExplorer />} />
          <Route path="tasks" element={<Tasks />} />
          <Route path="tasks/:projectId" element={<Tasks />} />
          <Route path="reviews" element={<PullRequests />} />
          <Route path="repositories/:repoId/pulls" element={<PullRequests />} />
          <Route path="pulls/:pullId" element={<ReviewWorkspace />} />
          <Route path="reviews/:reviewId" element={<ReviewWorkspace />} />
          <Route path="testing" element={<Testing />} />
          <Route path="repositories/:repoId/testing" element={<Testing />} />
          <Route path="test-runs/:runId" element={<TestRunPage />} />
          <Route path="regressions/:reportId" element={<RegressionPage />} />
          <Route path="investigations" element={<Investigations />} />
          <Route path="investigations/:invId" element={<InvestigationPage />} />
          <Route path="analytics" element={<Analytics />} />
          <Route path="settings" element={<Settings />} />
          <Route path="*" element={<NotFound />} />
        </Route>
        <Route path="*" element={<NotFound />} />
      </Routes>
    </Suspense>
  )
}
