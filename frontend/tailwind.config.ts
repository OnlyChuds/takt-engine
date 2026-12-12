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
        canvas: "#F5F5F9",
        surface: "#FFFFFF",
        subtle: "#F5F5F7",
        hairline: "rgba(0, 0, 0, 0.06)",
        strong: "rgba(0, 0, 0, 0.14)",
        apple: {
          accent: "#5856D6",
          "accent-hover": "#4947C4",
          "accent-active": "#3D3BB2",
          titanium: "#F5F5F9",
        },
        ink: {
          primary: "#1D1D1F",
          secondary: "#6E6E73",
          muted: "#86868B",
        },
        semantic: {
          critical: "#FF3B30",
          "critical-text": "#D70015",
          warning: "#FF9500",
          "warning-text": "#B25000",
          success: "#34C759",
          "success-text": "#1D8348",
          info: "#5856D6",
        },
      },
      fontFamily: {
        display: [
          "-apple-system",
          "BlinkMacSystemFont",
          "SF Pro Display",
          "var(--font-display)",
          "system-ui",
          "sans-serif",
        ],
        sans: [
          "-apple-system",
          "BlinkMacSystemFont",
          "SF Pro Text",
          "var(--font-sans)",
          "system-ui",
          "sans-serif",
        ],
        mono: [
          "SF Mono",
          "ui-monospace",
          "SFMono-Regular",
          "var(--font-mono)",
          "monospace",
        ],
      },
      boxShadow: {
        "apple-card":
          "0 1px 2px rgba(0, 0, 0, 0.03), 0 8px 24px rgba(0, 0, 0, 0.035)",
        "apple-elevated":
          "0 2px 6px rgba(0, 0, 0, 0.04), 0 18px 48px rgba(0, 0, 0, 0.08)",
        "apple-modal":
          "0 24px 70px rgba(0, 0, 0, 0.18), 0 0 0 1px rgba(0, 0, 0, 0.05)",
      },
    },
  },
  plugins: [],
};

export default config;
