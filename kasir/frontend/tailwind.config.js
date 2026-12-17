const plugin = require('tailwindcss/plugin');

/** @type {import('tailwindcss').Config} */
module.exports = {
  content: ['../app/templates/**/*.html', '../app/static/js/**/*.js', '../app/**/*.py'],
  theme: {
    extend: {
      colors: {
        brand: {
          50: '#f3f0ff', 100: '#e9e3ff', 200: '#d4caff', 300: '#b5a2fe', 400: '#9070fb',
          500: '#7546f8', 600: '#6236f5', 700: '#5226d9', 800: '#4420b1', 900: '#391d8f', 950: '#22105a',
        },
      },
      fontFamily: { sans: ['"Inter Variable"', 'Inter', 'system-ui', 'sans-serif'] },
      boxShadow: { soft: '0 1px 2px rgb(15 23 42 / 0.04), 0 8px 24px rgb(15 23 42 / 0.06)' },
    },
  },
  plugins: [
    require('@tailwindcss/forms'),
    // Landscape tablets. A plugin variant (not a raw screen) so the max-* variants keep working.
    plugin(({ addVariant }) => { addVariant('short', '@media (max-height: 700px)'); }),
  ],
};
