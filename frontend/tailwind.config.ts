import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./src/pages/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/components/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/app/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors: {
        slatebrand: {
          50: "#f5f7fa",
          100: "#eaeef5",
          700: "#1e3a5f",
          800: "#162944",
          900: "#0f1c2e",
        },
      },
    },
  },
  plugins: [],
};
export default config;
