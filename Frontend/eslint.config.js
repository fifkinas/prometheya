import js from '@eslint/js';
import globals from 'globals';
import jsxA11y from 'eslint-plugin-jsx-a11y';
import reactHooks from 'eslint-plugin-react-hooks';
import reactRefresh from 'eslint-plugin-react-refresh';
import tseslint from 'typescript-eslint';
import { defineConfig, globalIgnores } from 'eslint/config';

export default defineConfig([
    globalIgnores(['dist', 'coverage']),
    {
        files: ['**/*.{ts,tsx}'],
        extends: [
            js.configs.recommended,
            // Type-aware strict + stylistic: the recommended set missed whole bug
            // classes (floating promises, unsafe any flows, always-true conditions).
            tseslint.configs.strictTypeChecked,
            tseslint.configs.stylisticTypeChecked,
            reactHooks.configs.flat.recommended,
            reactRefresh.configs.vite,
            // Accessibility is checked by the linter, not by eyeballing. This rule
            // set catches what used to be found by hand: <div onClick> without a
            // role or keyboard handler, buttons without an accessible name,
            // <label> not bound to its field.
            jsxA11y.flatConfigs.recommended,
        ],
        languageOptions: {
            ecmaVersion: 2020,
            globals: globals.browser,
            parserOptions: {
                // Every file is type-checked against the project it belongs to
                // (app / node / test tsconfigs), discovered automatically.
                projectService: true,
                tsconfigRootDir: import.meta.dirname,
            },
        },
        rules: {
            // All seven autoFocus usages in the project are either a field inside a
            // just-opened dialog or the first step of the shop-floor kiosk, where
            // the worker types a code immediately. The rule warns against autoFocus
            // on page load; none exists here, and forcing someone in gloves to tap
            // the field first is worse than the violation itself.
            'jsx-a11y/no-autofocus': 'off',

            // `onClick={() => setX(1)}` — the arrow-shorthand-returning-void pattern
            // appears ~190 times and is idiomatic React; wrapping each in braces is
            // churn with no behavioural content.
            '@typescript-eslint/no-confusing-void-expression': 'off',

            // `value || 'fallback'` is load-bearing all over the UI: empty strings
            // (specialization, detail, comment) must fall through to the fallback.
            // A mechanical switch to ?? would change what workers see on screen.
            '@typescript-eslint/prefer-nullish-coalescing': 'off',

            // api/validate.ts deliberately REPORTS contract drift and passes the
            // payload through unvalidated, so the static types are honest only when
            // the backend behaves. The "unnecessary" defensive conditions on API
            // data are exactly the screens' protection against that drift.
            '@typescript-eslint/no-unnecessary-condition': 'off',

            // Numbers in Ukrainian UI strings (counts, payroll ids) are ubiquitous
            // and render exactly as intended.
            '@typescript-eslint/restrict-template-expressions': ['error', { allowNumber: true }],

            // Everything goes through src/lib/log.ts (dev-gated, errors to
            // Sentry); a stray console.* on a wall kiosk reaches nobody.
            'no-console': 'error',

            // Async event handlers (`onClick={handleLogout}`) are idiomatic React —
            // React ignores the returned promise by design. Other positions
            // (arguments, return values) remain checked.
            '@typescript-eslint/no-misused-promises': [
                'error',
                { checksVoidReturn: { attributes: false } },
            ],
        },
    },
    {
        // «Ж-1d» (03.10.2026): one money format for the whole site. Three
        // formatters and six hand-written «…₴» strings had drifted apart
        // («12 480 ₴», «₴1 500», «1583200₴», «грн/год» beside «₴»); a sum or a
        // unit is now written only by src/lib/money.ts. Comments are not
        // literals, so a comment may still quote «12 480 ₴». Tests assert the
        // rendered text and are exempt.
        files: ['src/**/*.{ts,tsx}'],
        ignores: ['src/lib/money.ts', '**/*.test.{ts,tsx}', 'src/test/**'],
        rules: {
            'no-restricted-syntax': [
                'error',
                ...[
                    'Literal[value=/₴|грн/]',
                    'TemplateElement[value.raw=/₴|грн/]',
                    'JSXText[value=/₴|грн/]',
                ].map((selector) => ({
                    selector,
                    message:
                        'Money is written by @/lib/money (money, moneyFromKopecks, perHour, ratePair, PER_HOUR, PER_UNIT); «₴» and «грн» do not belong in a string literal.',
                })),
            ],
        },
    },
    {
        // Tests assert against fixtures they created one line earlier: `!` on a
        // just-queried element, empty stubs for listener interfaces, and any-typed
        // mocks are the working idiom, not a hazard. Production code keeps all
        // three rules.
        files: ['**/*.test.{ts,tsx}', 'src/test/**'],
        rules: {
            'no-console': 'off',
            '@typescript-eslint/no-non-null-assertion': 'off',
            '@typescript-eslint/no-empty-function': 'off',
            '@typescript-eslint/no-unsafe-assignment': 'off',
            '@typescript-eslint/no-unsafe-return': 'off',
        },
    },
    {
        // Node-side config files are not part of the browser app project.
        files: ['*.config.{js,ts}', 'vitest.config.ts'],
        extends: [tseslint.configs.disableTypeChecked],
    },
]);
