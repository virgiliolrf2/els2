import { useEffect } from 'react'
import { useSettingsStore } from '@/store/settings'

const FONT_MAP: Record<string, string> = {
  default: "'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif",
  sans: "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif",
  system: 'system-ui, sans-serif',
  dyslexia: "'OpenDyslexic', 'Comic Sans MS', cursive, sans-serif",
}

export function useThemeEffect() {
  const theme = useSettingsStore((s) => s.theme)
  const chatFont = useSettingsStore((s) => s.chatFont)

  // Dark mode
  useEffect(() => {
    const root = document.documentElement

    const apply = (dark: boolean) => {
      root.classList.toggle('dark', dark)
    }

    if (theme === 'dark') {
      apply(true)
      return
    }

    if (theme === 'light') {
      apply(false)
      return
    }

    // auto — follow system preference
    const mq = window.matchMedia('(prefers-color-scheme: dark)')
    apply(mq.matches)
    const handler = (e: MediaQueryListEvent) => apply(e.matches)
    mq.addEventListener('change', handler)
    return () => mq.removeEventListener('change', handler)
  }, [theme])

  // Font
  useEffect(() => {
    document.body.style.fontFamily = FONT_MAP[chatFont] ?? FONT_MAP.default
  }, [chatFont])
}
