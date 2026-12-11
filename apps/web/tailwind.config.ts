import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./src/components/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/features/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/app/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors: {
        background: "var(--background)",
        foreground: "var(--foreground)",
        brand: {
          50: "#fff8f1",
          100: "#feefdc",
          200: "#fcdbb8",
          300: "#f9be88",
          400: "#f59654",
          500: "#f0752c",
          600: "#e15721",
          700: "#bb401c",
          800: "#95341d",
          900: "#792d1b",
          950: "#41140b",
        },
      },
    },
  },
  plugins: [],
};

export default config;
