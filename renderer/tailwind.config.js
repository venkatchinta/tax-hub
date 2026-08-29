/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      colors: {
        ink: '#0F1B24',       // deep petrol — chrome and text
        canvas: '#E8E5DE',    // the desk the documents sit on
        paper: '#FBFAF7',     // document surfaces
        rule: '#D3CFC6',      // hairline borders, like form rules
        ledger: '#1F5D8C',    // action blue
        amber: '#B0700C',     // needs review
        verified: '#2C6A4E',  // confirmed
        danger: '#9B3226',
      },
      borderRadius: { sm: '3px' },
    },
  },
  plugins: [],
};
