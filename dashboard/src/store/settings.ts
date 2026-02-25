import { create } from 'zustand'
import { persist, createJSONStorage, type StateStorage } from 'zustand/middleware'

interface SettingsState {
  // Notifications
  emailNotifs: boolean
  jobCompleteAlerts: boolean
  jobFailedAlerts: boolean
  setEmailNotifs: (v: boolean) => void
  setJobCompleteAlerts: (v: boolean) => void
  setJobFailedAlerts: (v: boolean) => void

  // Profile
  displayName: string
  setDisplayName: (v: string) => void
  jobRole: string
  setJobRole: (v: string) => void
  preferences: string
  setPreferences: (v: string) => void

  // Appearance
  theme: 'light' | 'dark' | 'auto'
  setTheme: (v: 'light' | 'dark' | 'auto') => void
  chatFont: 'default' | 'sans' | 'system' | 'dyslexia'
  setChatFont: (v: 'default' | 'sans' | 'system' | 'dyslexia') => void
  language: 'en' | 'pt'
  setLanguage: (v: 'en' | 'pt') => void
}

/** Read the current user's wallet_id from the auth localStorage entry. */
function getUserId(): string {
  try {
    const raw = localStorage.getItem('elysium-auth')
    if (raw) {
      const parsed = JSON.parse(raw)
      return parsed?.state?.user?.wallet_id || 'default'
    }
  } catch { /* ignore */ }
  return 'default'
}

/**
 * Storage adapter that scopes settings per user.
 * Keys are stored as `elysium-settings:{wallet_id}`.
 * Falls back to the old global `elysium-settings` key for migration.
 */
const userScopedStorage: StateStorage = {
  getItem: (name) => {
    const scoped = localStorage.getItem(`${name}:${getUserId()}`)
    if (scoped) return scoped
    // Migrate: first load falls back to the old global key
    return localStorage.getItem(name)
  },
  setItem: (name, value) => localStorage.setItem(`${name}:${getUserId()}`, value),
  removeItem: (name) => localStorage.removeItem(`${name}:${getUserId()}`),
}

export const useSettingsStore = create<SettingsState>()(
  persist(
    (set) => ({
      emailNotifs: true,
      jobCompleteAlerts: true,
      jobFailedAlerts: true,
      setEmailNotifs: (v) => set({ emailNotifs: v }),
      setJobCompleteAlerts: (v) => set({ jobCompleteAlerts: v }),
      setJobFailedAlerts: (v) => set({ jobFailedAlerts: v }),

      displayName: '',
      setDisplayName: (v) => set({ displayName: v }),
      jobRole: '',
      setJobRole: (v) => set({ jobRole: v }),
      preferences: '',
      setPreferences: (v) => set({ preferences: v }),

      theme: 'dark',
      setTheme: (v) => set({ theme: v }),
      chatFont: 'default',
      setChatFont: (v) => set({ chatFont: v }),
      language: 'pt',
      setLanguage: (v) => set({ language: v }),
    }),
    {
      name: 'elysium-settings',
      storage: createJSONStorage(() => userScopedStorage),
    },
  ),
)
