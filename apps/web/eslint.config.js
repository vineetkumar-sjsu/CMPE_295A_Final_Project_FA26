import js from "@eslint/js";
import reactHooks from "eslint-plugin-react-hooks";
import globals from "globals";
import tseslint from "typescript-eslint";

export default tseslint.config(
  { ignores: ["dist", "node_modules", "src/api/schema.d.ts", "playwright-report", "test-results"] },
  {
    extends: [js.configs.recommended, ...tseslint.configs.recommended],
    files: ["**/*.{ts,tsx}"],
    languageOptions: { ecmaVersion: 2023, globals: globals.browser },
    plugins: { "react-hooks": reactHooks },
    rules: {
      ...reactHooks.configs.recommended.rules,
      // P2-SP-05: every markdown render goes through components/Markdown.tsx (rehype-sanitize),
      // and no component injects raw HTML (agent content is untrusted).
      "no-restricted-imports": [
        "error",
        {
          paths: [
            {
              name: "react-markdown",
              message: "Render markdown with components/Markdown (sanitized) instead.",
            },
            { name: "rehype-raw", message: "Raw HTML in markdown is not allowed." },
          ],
        },
      ],
      "no-restricted-syntax": [
        "error",
        {
          selector: "JSXAttribute[name.name='dangerouslySetInnerHTML']",
          message: "Do not inject raw HTML; render markdown with components/Markdown.",
        },
      ],
    },
  },
  {
    files: ["src/components/Markdown.tsx"],
    rules: { "no-restricted-imports": "off" },
  },
);
