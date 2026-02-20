import { create } from 'zustand'

export type SettingsTab =
  | 'general'
  | 'account'
  | 'privacy'
  | 'billing'
  | 'usage'
  | 'connectors'
  | 'api-keys'

function loadCollapsed(): Set<string> {
  try {
    const raw = localStorage.getItem('sidebar-collapsed')
    if (raw) return new Set(JSON.parse(raw) as string[])
  } catch { /* ignore */ }
  return new Set()
}

function saveCollapsed(groups: Set<string>) {
  localStorage.setItem('sidebar-collapsed', JSON.stringify([...groups]))
}

interface UIState {
  settingsOpen: boolean
  settingsTab: SettingsTab
  userPopoverOpen: boolean
  collapsedGroups: Set<string>
  openSettings: (tab?: SettingsTab) => void
  closeSettings: () => void
  setSettingsTab: (tab: SettingsTab) => void
  toggleUserPopover: () => void
  closeUserPopover: () => void
  toggleGroup: (id: string) => void
}

export const useUIStore = create<UIState>((set) => ({
  settingsOpen: false,
  settingsTab: 'general',
  userPopoverOpen: false,
  collapsedGroups: loadCollapsed(),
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
}))
