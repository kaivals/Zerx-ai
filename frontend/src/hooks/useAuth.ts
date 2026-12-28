import { useState, useEffect, useCallback, createContext, useContext } from 'react'
import { auth, setAccessToken, UserProfile, ApiError, ServerUnreachableError } from '../utils/api'

// A sleeping free-tier backend takes up to ~1 minute to wake; keep trying that long before giving up.
const WAKE_RETRY_MS = 90_000

interface AuthState {
  user: UserProfile | null
  loading: boolean
  login: (email: string, password: string) => Promise<void>
  register: (email: string, password: string, name?: string) => Promise<void>
  logout: () => Promise<void>
}

export const AuthContext = createContext<AuthState>({
  user: null,
  loading: true,
  login: async () => {},
  register: async () => {},
  logout: async () => {},
})

export function useAuth(): AuthState {
  return useContext(AuthContext)
}

export function useAuthProvider(): AuthState {
  const [user, setUser] = useState<UserProfile | null>(null)
  const [loading, setLoading] = useState(true)

  // On mount, try to restore session via refresh token cookie
  useEffect(() => {
    ;(async () => {
      const started = Date.now()
      try {
        for (;;) {
          try {
            const tokens = await auth.refresh()
            setAccessToken(tokens.access_token)
            setUser(await auth.me())
            break
          } catch (e) {
            if (!(e instanceof ServerUnreachableError) || Date.now() - started > WAKE_RETRY_MS) throw e
            await new Promise(r => setTimeout(r, 3000))
          }
        }
      } catch {
        setUser(null)
      } finally {
        setLoading(false)
      }
    })()
  }, [])

  const login = useCallback(async (email: string, password: string) => {
    const tokens = await auth.login(email, password)
    setAccessToken(tokens.access_token)
    const profile = await auth.me()
    setUser(profile)
  }, [])

  const register = useCallback(async (email: string, password: string, name?: string) => {
    const tokens = await auth.register(email, password, name)
    setAccessToken(tokens.access_token)
    const profile = await auth.me()
    setUser(profile)
  }, [])

  const logout = useCallback(async () => {
    try { await auth.logout() } catch {}
    setAccessToken(null)
    setUser(null)
  }, [])

  return { user, loading, login, register, logout }
}
