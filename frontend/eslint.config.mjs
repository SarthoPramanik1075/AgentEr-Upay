import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";

const eslintConfig = defineConfig([
  ...nextVitals,
  ...nextTs,
  {
    // Deliberate: state is hydrated from localStorage after mount (SSR-safe) and data hooks fetch in effects.
    rules: { "react-hooks/set-state-in-effect": "off" },
  },
  // Override default ignores of eslint-config-next.
  globalIgnores([
    // Default ignores of eslint-config-next:
    ".next/**",
    "out/**",
    "build/**",
    "next-env.d.ts",
    // End-to-end build and test output
    ".next-e2e/**",
    ".e2e-var/**",
    "playwright-report/**",
    "test-results/**",
  ]),
]);

export default eslintConfig;
