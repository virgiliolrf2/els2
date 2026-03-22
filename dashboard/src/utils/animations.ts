// DEPRECATED: Use @/lib/motion instead
// This file re-exports for backward compatibility

import { fadeUpDelayed } from '@/lib/motion'

const prefersReduced =
  typeof window !== 'undefined' &&
  window.matchMedia?.('(prefers-reduced-motion: reduce)').matches

const duration = prefersReduced ? 0 : 0.4
const ease = [0.25, 0.1, 0.25, 1] as const

/** @deprecated Use fadeUp variant from @/lib/motion */
export const fadeUp = (delay = 0) => fadeUpDelayed(delay)

/** @deprecated Use fadeScale variant from @/lib/motion */
export const fadeScale = (delay = 0) => ({
  initial: { opacity: 0, scale: prefersReduced ? 1 : 0.98 } as const,
  animate: { opacity: 1, scale: 1 } as const,
  transition: { delay: prefersReduced ? 0 : delay, duration, ease } as const,
})

/** @deprecated Use slideIn variant from @/lib/motion */
export const slideIn = (delay = 0) => ({
  initial: { opacity: 0, x: prefersReduced ? 0 : 20 } as const,
  animate: { opacity: 1, x: 0 } as const,
  transition: { delay: prefersReduced ? 0 : delay, duration, ease } as const,
})
