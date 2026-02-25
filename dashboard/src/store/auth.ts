import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import { useSettingsStore } from './settings'
import { useUIStore } from './ui'

interface User {
  email: string
  wallet_id: string
  balance: number
  plan: string
}

interface AuthState {
  token: string | null
  user: User | null
  setAuth: (token: string, user: User) => void
  updateBalance: (balance: number) => void
  updatePlan: (plan: string) => void
  logout: () => void
}

export const useAuthStore = create<AuthState>()(
  persist(
    (set) => ({
      token: null,
      user: null,
      setAuth: (token, user) => {
        set({ token, user })
        // Rehydrate per-user preferences from scoped storage
        useSettingsStore.persist.rehydrate()
        useUIStore.getState().reloadCollapsed()
      },
      updateBalance: (balance) =>
        set((s) => (s.user ? { user: { ...s.user, balance } } : {})),
      updatePlan: (plan) =>
        set((s) => (s.user ? { user: { ...s.user, plan } } : {})),
      logout: () => {
        set({ token: null, user: null })
        // Rehydrate preferences (falls back to defaults for no user)
        useSettingsStore.persist.rehydrate()
        useUIStore.getState().reloadCollapsed()
      },
    }),
    { name: 'elysium-auth' },
  ),
)
