import js from "@eslint/js";
import reactHooks from "eslint-plugin-react-hooks";
import { noHardcodedColors } from "@vet/ui/eslint-rule";
import { noRawElements } from "@vet/ui/eslint-rule-elements";
import { noHardcodedSizes } from "@vet/ui/eslint-rule-sizes";
import globals from "globals";
import tseslint from "typescript-eslint";

// FE-02 (colours come from the tokens of @vet/ui only) is the rule of the package, so both repositories apply one.

const RELATIVE = "Import by a relative path: the Workspace shell maps `@` to its own src, not this app's.";
const UI_FILES = "(^|/)node_modules/@vet/ui(/|$)|^@vet/ui/(?!ring$|test-support$|theme\\.css$)";
const UI_MESSAGE = "Import from `@vet/ui` (or `@vet/ui/test-support` in a test), never from a file of it.";
const SWR_MESSAGE =
	"The Workspace reads through the SWR inside `frappe-react-sdk`; the `swr` package is another cache the screens never show. Bind a mutate to the read with `useFrappeGetCall` (the hooks the shell shares to apps).";

export default tseslint.config(
	{ ignores: ["node_modules", "dist"] },
	js.configs.recommended,
	...tseslint.configs.recommended,
	{
		files: ["src/**/*.{ts,tsx}"],
		languageOptions: { ecmaVersion: 2023, globals: globals.browser },
		plugins: { vet: { rules: { "no-hardcoded-colors": noHardcodedColors, "no-hardcoded-sizes": noHardcodedSizes, "no-raw-elements": noRawElements } } },
		extends: [reactHooks.configs.flat.recommended],
		rules: {
			"vet/no-hardcoded-colors": "error",
			"vet/no-hardcoded-sizes": "error",
			"vet/no-raw-elements": "error",
			"no-restricted-imports": [
				"error",
				{
					patterns: [
						{
							// The shell compiles these files with its own `@` (its `src`): the imports are relative.
							regex: "^@/",
							message: RELATIVE,
						},
						{
							// The test-only alias of the file a test replaces (see vite.config.ts); production code names none.
							regex: "^@vet/ui-src/",
							message: "`@vet/ui-src` is for `vi.mock` in tests only.",
						},
						{
							// The shared code is `@vet/ui`; the files of the package are never reached by their path.
							regex: UI_FILES,
							message: UI_MESSAGE,
						},
						{ regex: "^swr(/|$)", message: SWR_MESSAGE },
					],
				},
			],
		},
	},
	{
		files: ["*.config.{js,ts}", "scripts/**/*.{js,mjs}"],
		languageOptions: { globals: globals.node },
	},
	{
		// Test fixtures contain colour strings on purpose, to prove the rule catches them.
		files: ["src/**/*.test.ts", "src/**/*.test.tsx"],
		rules: {
			"vet/no-hardcoded-colors": "off",
			"vet/no-hardcoded-sizes": "off",
			"vet/no-raw-elements": "off",
			"no-restricted-imports": [
				"error",
				{
					patterns: [
						{ regex: "^@/", message: RELATIVE },
						{ regex: UI_FILES, message: UI_MESSAGE },
						{ regex: "^swr(/|$)", message: SWR_MESSAGE },
					],
				},
			],
		},
	}
);
