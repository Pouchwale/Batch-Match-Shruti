/** PouchWale tokens as Tailwind theme values. */
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      colors: {
        ink: '#111111', fg2: '#4A4A4A',
        yellow: { DEFAULT: '#F3E33F', tint: '#FAF1A6', shade: '#D9C92A' },
        pink: { DEFAULT: '#FE4587', tint: '#FFB5D1', shade: '#D52A6C' },
        blue: { DEFAULT: '#149EDA', tint: '#9CD9EE', shade: '#0E7BAB' },
        orange: { DEFAULT: '#FF561D', tint: '#FFB59A', shade: '#DB3E0B' },
      },
      fontFamily: {
        display: ['Mada', '"Archivo Black"', 'system-ui', 'sans-serif'],
        body: ['Mulish', 'Inter', 'system-ui', 'sans-serif'],
      },
      borderRadius: { sm: '6px', md: '12px', lg: '20px', xl: '32px' },
      boxShadow: {
        sm: '0 2px 0 0 #111111', md: '4px 4px 0 0 #111111', stamp: '6px 6px 0 0 #111111',
        lg: '8px 8px 0 0 #111111', pop: '6px 6px 0 0 #FE4587', yel: '6px 6px 0 0 #F3E33F',
        ring: '0 0 0 2px #FFFFFF, 0 0 0 5px #FE4587',
      },
      transitionTimingFunction: { pw: 'cubic-bezier(0.2,0.8,0.2,1)', bounce: 'cubic-bezier(0.34,1.56,0.64,1)' },
      transitionDuration: { fast: '140ms', base: '220ms', slow: '360ms' },
      letterSpacing: { caps: '0.04em', display: '-0.01em' },
    },
  },
  plugins: [],
}
