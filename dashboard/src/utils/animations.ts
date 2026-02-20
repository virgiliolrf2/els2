/** Standard fade-up animation — used by "Develop" group pages */
export const fadeUp = (delay = 0) => ({
  initial: { opacity: 0, y: 16 } as const,
  animate: { opacity: 1, y: 0 } as const,
  transition: { delay, duration: 0.4, ease: [0.25, 0.1, 0.25, 1] } as const,
})

/** Subtle scale animation — used by "Optimize" group pages */
export const fadeScale = (delay = 0) => ({
  initial: { opacity: 0, scale: 0.98 } as const,
  animate: { opacity: 1, scale: 1 } as const,
  transition: { delay, duration: 0.4, ease: [0.25, 0.1, 0.25, 1] } as const,
})

/** Slide-in from right animation — used by "Operate" group pages */
export const slideIn = (delay = 0) => ({
  initial: { opacity: 0, x: 20 } as const,
  animate: { opacity: 1, x: 0 } as const,
  transition: { delay, duration: 0.4, ease: [0.25, 0.1, 0.25, 1] } as const,
})
