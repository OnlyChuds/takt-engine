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
        canvas: "#F8F9FA",
        surface: "#FFFFFF",
        subtle: "#F3F4F6",
        hairline: "#E5E7EB",
        strong: "#D1D5DB",
        ink: {
          primary: "#111827",
          secondary: "#4B5563",
          muted: "#6B7280",
        },
        semantic: {
          critical: "#DC2626",
          warning: "#D97706",
          success: "#059669",
          info: "#2563EB",
        },
      },
      fontFamily: {
        sans: ["var(--font-sans)", "system-ui", "sans-serif"],
        mono: ["var(--font-mono)", "ui-monospace", "monospace"],
      },
    },
  },
  plugins: [],
};

export default config;
