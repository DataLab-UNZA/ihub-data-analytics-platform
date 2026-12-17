import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import noUnsanitized from "eslint-plugin-no-unsanitized";
import security from "eslint-plugin-security";

export default defineConfig([
  ...nextVitals,
  // Security rules (ADR-028, M4): no raw HTML from data, no eval-like calls, no unsafe regexes.
  noUnsanitized.configs.recommended,
  security.configs.recommended,
  {
    rules: {
      // React escapes text; raw HTML would bypass that and the Content-Security-Policy's intent.
      "react/no-danger": "error",
      "no-eval": "error",
      "no-implied-eval": "error",
      "no-new-func": "error",
      // Flags every obj[key]; our keys come from fixed tables and the API, not from a
      // prototype-polluting merge, so it reports only false alarms and would hide real ones.
      "security/detect-object-injection": "off",
    },
  },
  {
    // The tests read the app's own source files to audit them; no path comes from a user.
    files: ["tests/**"],
    rules: { "security/detect-non-literal-fs-filename": "off" },
  },
  globalIgnores([".next/**", "out/**", "build/**", "node_modules/**"]),
]);
