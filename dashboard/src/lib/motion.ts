import type { Transition, Variants } from 'framer-motion'

/* ═══════════════════════════════════════
   Elysium Motion System
   Single source of truth for all animation.
   Import from '@/lib/motion' — never define
   spring configs or variants inline.
   ═══════════════════════════════════════ */

const prefersReduced =
  typeof window !== 'undefined' &&
  window.matchMedia?.('(prefers-reduced-motion: reduce)').matches

// ── Spring Configurations ──────────────────────────────────────────

/** General-purpose spring — cards, panels, page transitions */
export const springDefault: Transition = prefersReduced
  ? { duration: 0 }
  : { type: 'spring', stiffness: 300, damping: 30 }

/** Quick, snappy spring — buttons, toggles, small UI */
export const springSnappy: Transition = prefersReduced
  ? { duration: 0 }
  : { type: 'spring', stiffness: 500, damping: 35 }

/** Soft, gentle spring — page entrances, modals, large movements */
export const springGentle: Transition = prefersReduced
  ? { duration: 0 }
  : { type: 'spring', stiffness: 200, damping: 25 }

// ── Animation Variants ─────────────────────────────────────────────

/** Fade up — page entrances, section reveals */
export const fadeUp: Variants = {
  hidden: { opacity: 0, y: prefersReduced ? 0 : 12 },
  visible: { opacity: 1, y: 0, transition: springGentle },
}

/** Fade with scale — modals, card entrances */
export const fadeScale: Variants = {
  hidden: { opacity: 0, scale: prefersReduced ? 1 : 0.97 },
  visible: { opacity: 1, scale: 1, transition: springGentle },
}

/** Slide in from right — panels, drawers */
export const slideIn: Variants = {
  hidden: { opacity: 0, x: prefersReduced ? 0 : 16 },
  visible: { opacity: 1, x: 0, transition: springDefault },
}

/** Stagger container — wrap lists/grids for sequential animation */
export const staggerContainer: Variants = {
  hidden: { opacity: 0 },
  visible: {
    opacity: 1,
    transition: {
      staggerChildren: prefersReduced ? 0 : 0.06,
      delayChildren: prefersReduced ? 0 : 0.08,
    },
  },
}

/** Stagger child item — use inside staggerContainer */
export const staggerItem: Variants = {
  hidden: { opacity: 0, y: prefersReduced ? 0 : 10 },
  visible: { opacity: 1, y: 0, transition: springDefault },
}

// ── Interaction Variants ───────────────────────────────────────────

/** Card hover — lift + glow */
export const cardHover = prefersReduced
  ? {}
  : {
      y: -3,
      transition: springDefault,
    }

/** Button tap — spring compress */
export const buttonTap = prefersReduced
  ? {}
  : { scale: 0.96 }

// ── Helpers ────────────────────────────────────────────────────────

/** Calculate stagger delay for manual usage */
export function stagger(index: number, base = 0.06): number {
  return prefersReduced ? 0 : index * base
}

/** Legacy compat — function-style fadeUp(delay) */
export function fadeUpDelayed(delay = 0) {
  const d = prefersReduced ? 0 : delay
  return {
    initial: { opacity: 0, y: prefersReduced ? 0 : 12 } as const,
    animate: { opacity: 1, y: 0 } as const,
    transition: { ...springGentle, delay: d } as const,
  }
}
