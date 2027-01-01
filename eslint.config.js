import js from "@eslint/js";
import globals from "globals";

const page = "src/dcipher/web/dashboard/static";

export default [
  { files: [`${page}/*.js`, "tests/js/*.mjs", "*.js"] },
  { ignores: ["**/.venv/", "**/build/"] },
  js.configs.recommended,
  {
    rules: {
      eqeqeq: "error",
      "no-restricted-globals": ["error", "event", "name", "status", "top"],
      "no-var": "error",
      "no-unused-vars": ["error", { args: "after-used", argsIgnorePattern: "^_" }],
      "prefer-const": "error",
    },
  },
  { files: [`${page}/*.js`], languageOptions: { globals: { ...globals.browser, Theme: "readonly" } } },
  { files: [`${page}/theme.js`], languageOptions: { sourceType: "script" }, rules: { "no-redeclare": "off", "no-unused-vars": "off" } },
  { files: ["tests/js/*.mjs"], languageOptions: { globals: globals.node } },
];
