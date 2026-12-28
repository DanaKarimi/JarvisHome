/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        radar: {
          bg: "#090d16",
          surface: "#0f172a",
          line: "#1e293b",
          accent: "#38bdf8",
        },
      },
    },
  },
  plugins: [],
};
