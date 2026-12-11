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
        canvas: "#F5F5F7",
        surface: "#FFFFFF",
        subtle: "#F5F5F7",
        hairline: "rgba(0, 0, 0, 0.06)",
        strong: "rgba(0, 0, 0, 0.14)",
        apple: {
          blue: "#0071E3",
          "blue-hover": "#0077ED",
          "blue-active": "#0066CC",
          titanium: "#F5F5F7",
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
          info: "#0071E3",
        },
      },
      fontFamily: {
        sans: [
          "-apple-system",
          "BlinkMacSystemFont",
          "SF Pro Display",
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
