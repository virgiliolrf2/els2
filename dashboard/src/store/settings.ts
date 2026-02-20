import { create } from 'zustand'
import { persist } from 'zustand/middleware'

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

      theme: 'light',
      setTheme: (v) => set({ theme: v }),
      chatFont: 'default',
      setChatFont: (v) => set({ chatFont: v }),
      language: 'pt',
      setLanguage: (v) => set({ language: v }),
    }),
    { name: 'elysium-settings' },
  ),
)
