/** @type {import('tailwindcss').Config} */
module.exports = {
  darkMode: 'class',
  content: [
    './index.html',
    './consumer/**/*.{html,js}',
    './vendor/**/*.{html,js}',
    './admin/**/*.{html,js}',
    './assets/js/**/*.js',
  ],
  theme: {
    extend: {
      colors: {
        brand: '#4A062e',
        darkbg: '#000000',
        darkcard: '#121212',
        darkborder: '#2a2a2a',
      },
      fontFamily: {
        sans: ['"Plus Jakarta Sans"', 'sans-serif'],
      },
    },
  },
  plugins: [],
};
