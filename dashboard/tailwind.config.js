/** @type {import('tailwindcss').Config} */
export default {
  darkMode: 'class',
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        /* ── Brand Identity (unchanged) ────────────────────────── */
        brand: {
          50: '#ecfdf5',
          100: '#d1fae5',
          200: '#a7f3d0',
          300: '#6ee7b7',
          400: '#34d399',
          500: '#10b981',
          600: '#059669',
          700: '#047857',
          800: '#065f46',
          900: '#064e3b',
          950: '#022c22',
        },
        cyan: {
          400: '#22d3ee',
          500: '#06b6d4',
          600: '#0891b2',
        },

        /* ── Surface Palette (unchanged) ──────────────────────── */
        surface: {
          0: '#0a0b10',
          1: '#12131a',
          2: '#16171f',
          3: '#1c1d27',
          4: '#22232e',
          5: '#2a2c38',
        },

        /* ── Semantic Tokens (NEW) ────────────────────────────── */
        canvas: {
          DEFAULT: '#0a0b10',
          subtle: '#0e0f16',
        },
        line: {
          DEFAULT: 'rgba(255, 255, 255, 0.06)',
          subtle: 'rgba(255, 255, 255, 0.03)',
          emphasis: 'rgba(255, 255, 255, 0.10)',
        },
        text: {
          primary: '#f0f0f3',
          secondary: '#a0a0ab',
          tertiary: '#63636e',
          inverse: '#0a0b10',
        },
        status: {
          success: '#34d399',
          warning: '#fbbf24',
          error: '#f87171',
          info: '#60a5fa',
        },
      },

      fontFamily: {
        sans: [
          'Inter',
          '-apple-system',
          'BlinkMacSystemFont',
          'Segoe UI',
          'Roboto',
          'Helvetica Neue',
          'Arial',
          'sans-serif',
        ],
        display: [
          'Space Grotesk',
          'Inter',
          '-apple-system',
          'BlinkMacSystemFont',
          'sans-serif',
        ],
        mono: [
          'JetBrains Mono',
          'Fira Code',
          'Consolas',
          'Monaco',
          'monospace',
        ],
      },

      fontSize: {
        'display-lg': ['2.25rem', { lineHeight: '1.2', letterSpacing: '-0.025em', fontWeight: '600' }],
        'display': ['1.875rem', { lineHeight: '1.2', letterSpacing: '-0.025em', fontWeight: '600' }],
        'display-sm': ['1.5rem', { lineHeight: '1.3', letterSpacing: '-0.02em', fontWeight: '600' }],
        'body-lg': ['1rem', { lineHeight: '1.6' }],
        'body': ['0.875rem', { lineHeight: '1.6' }],
        'body-sm': ['0.8125rem', { lineHeight: '1.5' }],
        'caption': ['0.75rem', { lineHeight: '1.5' }],
        'micro': ['0.6875rem', { lineHeight: '1.4' }],
      },

      borderRadius: {
        '2xl': '1rem',
        '3xl': '1.5rem',
      },

      boxShadow: {
        /* Legacy (keep for backward compat) */
        soft: '0 1px 3px 0 rgb(0 0 0 / 0.04), 0 1px 2px -1px rgb(0 0 0 / 0.04)',
        card: '0 2px 8px -2px rgb(0 0 0 / 0.06), 0 1px 3px -1px rgb(0 0 0 / 0.06)',
        elevated: '0 8px 24px -4px rgb(0 0 0 / 0.08), 0 2px 8px -2px rgb(0 0 0 / 0.04)',

        /* Glass system (NEW) */
        'glass': '0 0 0 1px rgba(255,255,255,0.06), 0 1px 2px rgba(0,0,0,0.3)',
        'glass-hover': '0 0 0 1px rgba(255,255,255,0.08), 0 4px 12px rgba(0,0,0,0.4)',
        'glass-elevated': '0 8px 32px -8px rgba(0,0,0,0.5), 0 0 0 1px rgba(255,255,255,0.06)',
        'modal': '0 24px 64px -16px rgba(0,0,0,0.6), 0 0 0 1px rgba(255,255,255,0.06)',
        'inner-glow': 'inset 0 1px 0 0 rgba(255,255,255,0.05)',

        /* Brand glows (keep + add) */
        glow: '0 0 20px -4px rgb(16 185 129 / 0.3)',
        'glow-lg': '0 0 40px -8px rgb(16 185 129 / 0.4)',
        'glow-cyan': '0 0 20px -4px rgb(6 182 212 / 0.3)',
        'glow-sm': '0 0 16px -4px rgba(16,185,129,0.25)',
        'glow-md': '0 0 32px -8px rgba(16,185,129,0.30)',
        'glow-brand': '0 0 24px -4px rgba(16,185,129,0.40), 0 0 8px -2px rgba(6,182,212,0.20)',
        'brand-sm': '0 2px 8px -2px rgb(16 185 129 / 0.25)',
        'brand-md': '0 4px 16px -4px rgb(16 185 129 / 0.3)',
        'brand-lg': '0 8px 32px -8px rgb(16 185 129 / 0.35)',
      },

      backgroundImage: {
        'brand-gradient': 'linear-gradient(135deg, #10b981 0%, #06b6d4 100%)',
        'brand-gradient-r': 'linear-gradient(135deg, #06b6d4 0%, #10b981 100%)',
        'brand-gradient-subtle': 'linear-gradient(135deg, rgb(16 185 129 / 0.1) 0%, rgb(6 182 212 / 0.1) 100%)',
        'brand-gradient-vivid': 'linear-gradient(135deg, #34d399 0%, #22d3ee 100%)',
        'surface-gradient': 'linear-gradient(180deg, #12131a 0%, #0a0b10 100%)',
        'mesh-gradient': 'radial-gradient(at 20% 80%, rgb(16 185 129 / 0.08) 0%, transparent 50%), radial-gradient(at 80% 20%, rgb(6 182 212 / 0.06) 0%, transparent 50%)',
        'glass-gradient': 'linear-gradient(135deg, rgba(255,255,255,0.03) 0%, rgba(255,255,255,0.01) 100%)',
      },

      animation: {
        'pulse-slow': 'pulse 3s cubic-bezier(0.4, 0, 0.6, 1) infinite',
        'glow-pulse': 'glow-pulse 2s ease-in-out infinite alternate',
        'gradient-shift': 'gradient-shift 8s ease infinite',
        'breathe': 'breathe 3s ease-in-out infinite',
        'shimmer': 'shimmer 2s linear infinite',
        'mesh-drift': 'mesh-drift 20s ease-in-out infinite alternate',
      },

      keyframes: {
        'glow-pulse': {
          '0%': { boxShadow: '0 0 20px -4px rgb(16 185 129 / 0.3)' },
          '100%': { boxShadow: '0 0 30px -4px rgb(16 185 129 / 0.5)' },
        },
        'gradient-shift': {
          '0%, 100%': { backgroundPosition: '0% 50%' },
          '50%': { backgroundPosition: '100% 50%' },
        },
        breathe: {
          '0%, 100%': { opacity: '0.5', transform: 'scale(1)' },
          '50%': { opacity: '1', transform: 'scale(1.05)' },
        },
        shimmer: {
          '0%': { transform: 'translateX(-100%)' },
          '100%': { transform: 'translateX(100%)' },
        },
        'mesh-drift': {
          '0%': { transform: 'translate(0, 0)' },
          '100%': { transform: 'translate(30px, -20px)' },
        },
      },
    },
  },
  plugins: [],
}
