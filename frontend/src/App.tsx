import React from 'react'
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom'
import { AuthContext, useAuthProvider } from './hooks/useAuth'
import LoginPage from './pages/LoginPage'
import RegisterPage from './pages/RegisterPage'
import ChatPage from './pages/ChatPage'
import TokensPage from './pages/TokensPage'
import AdminPage from './pages/AdminPage'
import TracesPage from './pages/TracesPage'
import LimitsPage from './pages/LimitsPage'
import AgentsPage from './pages/AgentsPage'
import ConnectionsPage from './pages/ConnectionsPage'
import { ConnectionBanner, InstallPrompt, LoadingScreen } from './components/AppChrome'

function RequireAuth({ children }: { children: React.ReactNode }) {
  const { user, loading } = React.useContext(AuthContext)
  if (loading) return <LoadingScreen />
  if (!user) return <Navigate to="/login" replace />
  return <>{children}</>
}

export default function App() {
  const authState = useAuthProvider()

  return (
    <AuthContext.Provider value={authState}>
      <ConnectionBanner />
      <InstallPrompt />
      <BrowserRouter>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route path="/register" element={<RegisterPage />} />
          <Route path="/" element={<RequireAuth><ChatPage /></RequireAuth>} />
          <Route path="/c/:id" element={<RequireAuth><ChatPage /></RequireAuth>} />
          <Route path="/settings/tokens" element={<RequireAuth><TokensPage /></RequireAuth>} />
          <Route path="/connections" element={<RequireAuth><ConnectionsPage /></RequireAuth>} />
          <Route path="/agents" element={<RequireAuth><AgentsPage /></RequireAuth>} />
          <Route path="/connect/openrouter" element={<RequireAuth><ConnectionsPage /></RequireAuth>} />
          <Route path="/admin" element={<RequireAuth><AdminPage /></RequireAuth>} />
          <Route path="/admin/traces" element={<RequireAuth><TracesPage /></RequireAuth>} />
          <Route path="/admin/limits" element={<RequireAuth><LimitsPage /></RequireAuth>} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </BrowserRouter>
    </AuthContext.Provider>
  )
}
