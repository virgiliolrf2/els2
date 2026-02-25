/** @type {import('tailwindcss').Config} */
export default {
  darkMode: 'class',
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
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
        surface: {
          0: '#0a0b10',
          1: '#12131a',
          2: '#16171f',
          3: '#1c1d27',
          4: '#22232e',
          5: '#2a2c38',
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
      borderRadius: {
        '2xl': '1rem',
        '3xl': '1.5rem',
      },
      boxShadow: {
        soft: '0 1px 3px 0 rgb(0 0 0 / 0.04), 0 1px 2px -1px rgb(0 0 0 / 0.04)',
        card: '0 2px 8px -2px rgb(0 0 0 / 0.06), 0 1px 3px -1px rgb(0 0 0 / 0.06)',
        elevated: '0 8px 24px -4px rgb(0 0 0 / 0.08), 0 2px 8px -2px rgb(0 0 0 / 0.04)',
        glow: '0 0 20px -4px rgb(16 185 129 / 0.3)',
        'glow-lg': '0 0 40px -8px rgb(16 185 129 / 0.4)',
        'glow-cyan': '0 0 20px -4px rgb(6 182 212 / 0.3)',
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
      },
      animation: {
        'pulse-slow': 'pulse 3s cubic-bezier(0.4, 0, 0.6, 1) infinite',
        'glow-pulse': 'glow-pulse 2s ease-in-out infinite alternate',
        'gradient-shift': 'gradient-shift 8s ease infinite',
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
      },
    },
  },
  plugins: [],
}
