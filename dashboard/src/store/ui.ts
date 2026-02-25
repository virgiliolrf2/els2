import { create } from 'zustand'

export type SettingsTab =
  | 'general'
  | 'account'
  | 'privacy'
  | 'billing'
  | 'usage'
  | 'connectors'
  | 'cloud-accounts'
  | 'api-keys'

function getSidebarKey(): string {
  try {
    const raw = localStorage.getItem('elysium-auth')
    if (raw) {
      const parsed = JSON.parse(raw)
      const uid = parsed?.state?.user?.wallet_id
      if (uid) return `sidebar-collapsed:${uid}`
    }
  } catch { /* ignore */ }
  return 'sidebar-collapsed'
}

function loadCollapsed(): Set<string> {
  try {
    const key = getSidebarKey()
    const raw = localStorage.getItem(key)
    // Migrate: fall back to old global key
    if (!raw) {
      const fallback = localStorage.getItem('sidebar-collapsed')
      if (fallback) return new Set(JSON.parse(fallback) as string[])
    }
    if (raw) return new Set(JSON.parse(raw) as string[])
  } catch { /* ignore */ }
  return new Set()
}

function saveCollapsed(groups: Set<string>) {
  localStorage.setItem(getSidebarKey(), JSON.stringify([...groups]))
}

interface UIState {
  settingsOpen: boolean
  settingsTab: SettingsTab
  userPopoverOpen: boolean
  collapsedGroups: Set<string>
  sidebarOpen: boolean
  openSettings: (tab?: SettingsTab) => void
  closeSettings: () => void
  setSettingsTab: (tab: SettingsTab) => void
  toggleUserPopover: () => void
  closeUserPopover: () => void
  toggleGroup: (id: string) => void
  reloadCollapsed: () => void
  toggleSidebar: () => void
  closeSidebar: () => void
}

export const useUIStore = create<UIState>((set) => ({
  settingsOpen: false,
  settingsTab: 'general',
  userPopoverOpen: false,
  collapsedGroups: loadCollapsed(),
  sidebarOpen: false,
  openSettings: (tab = 'general') =>
    set({ settingsOpen: true, settingsTab: tab, userPopoverOpen: false }),
  closeSettings: () => set({ settingsOpen: false }),
  setSettingsTab: (tab) => set({ settingsTab: tab }),
  toggleUserPopover: () =>
    set((s) => ({ userPopoverOpen: !s.userPopoverOpen })),
  closeUserPopover: () => set({ userPopoverOpen: false }),
  toggleGroup: (id) =>
    set((s) => {
      const next = new Set(s.collapsedGroups)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      saveCollapsed(next)
      return { collapsedGroups: next }
    }),
  reloadCollapsed: () => set({ collapsedGroups: loadCollapsed() }),
  toggleSidebar: () => set((s) => ({ sidebarOpen: !s.sidebarOpen })),
  closeSidebar: () => set({ sidebarOpen: false }),
}))
