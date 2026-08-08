import js from '@eslint/js'
import globals from 'globals'
import jsxA11y from 'eslint-plugin-jsx-a11y'
import reactHooks from 'eslint-plugin-react-hooks'
import reactRefresh from 'eslint-plugin-react-refresh'
import tseslint from 'typescript-eslint'
import { defineConfig, globalIgnores } from 'eslint/config'

export default defineConfig([
  globalIgnores(['dist', 'coverage']),
  {
    files: ['**/*.{ts,tsx}'],
    extends: [
      js.configs.recommended,
      tseslint.configs.recommended,
      reactHooks.configs.flat.recommended,
      reactRefresh.configs.vite,
      // Доступність перевіряє лінтер, а не читання очима. Саме цей набір
      // правил ловить те, що доводилося знаходити вручну: <div onClick>
      // без ролі й обробника клавіатури, кнопки без доступної назви,
      // <label> без прив'язки до поля.
      jsxA11y.flatConfigs.recommended,
    ],
    languageOptions: {
      ecmaVersion: 2020,
      globals: globals.browser,
    },
    rules: {
      // Усі сім випадків autoFocus у проєкті — це або поле всередині щойно
      // відкритого діалогу, або перший крок кіоску на планшеті в цеху, де
      // працівник одразу набирає код. Правило застерігає від autoFocus при
      // завантаженні сторінки; жодного такого тут немає, а змушувати людину
      // в рукавичках спершу тицяти в поле — гірше за саме порушення.
      'jsx-a11y/no-autofocus': 'off',
    },
  },
])
