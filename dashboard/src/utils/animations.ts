const prefersReduced =
  typeof window !== 'undefined' &&
  window.matchMedia?.('(prefers-reduced-motion: reduce)').matches

const duration = prefersReduced ? 0 : 0.4
const ease = [0.25, 0.1, 0.25, 1] as const

/** Standard fade-up animation — used by "Develop" group pages */
export const fadeUp = (delay = 0) => ({
  initial: { opacity: 0, y: prefersReduced ? 0 : 16 } as const,
  animate: { opacity: 1, y: 0 } as const,
  transition: { delay: prefersReduced ? 0 : delay, duration, ease } as const,
})

/** Subtle scale animation — used by "Optimize" group pages */
export const fadeScale = (delay = 0) => ({
  initial: { opacity: 0, scale: prefersReduced ? 1 : 0.98 } as const,
  animate: { opacity: 1, scale: 1 } as const,
  transition: { delay: prefersReduced ? 0 : delay, duration, ease } as const,
})

/** Slide-in from right animation — used by "Operate" group pages */
export const slideIn = (delay = 0) => ({
  initial: { opacity: 0, x: prefersReduced ? 0 : 20 } as const,
  animate: { opacity: 1, x: 0 } as const,
  transition: { delay: prefersReduced ? 0 : delay, duration, ease } as const,
})
