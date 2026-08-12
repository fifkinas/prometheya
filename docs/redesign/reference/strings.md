# Canonical strings

Two registries: the shared Ukrainian glossary (new/renamed strings used by
more than one phase) and the frozen-until-Phase-7 Russian registry. Per-screen
strings that appear once live in their owning phase file, not here.

## 1. Shared glossary (exact spelling, casing, punctuation)

| Key | String | Notes |
|---|---|---|
| control-panel.title | Панель керування | replaces «КОМАНДНИЙ ЦЕНТР»; sentence case, never uppercase |
| control-panel.brand | Прометея | sidebar brand block |
| foreman.title | Панель бригадира | unchanged wording, restyled |
| nav.overview | Огляд | ex «Головна» |
| nav.warehouse | Склад | |
| nav.hr | HR-календар | |
| nav.batteries | Батареї | |
| nav.staff | Штат | |
| nav.print | Друк | |
| nav.audit | Журнал | full form «Журнал дій» in the section heading |
| action.salary | Зарплата | TopBar action |
| action.logout | Вийти | everywhere; confirm dialog title «Вийти з профілю?» |
| action.save-shift | Зберегти зміну | ex «💾 Зберегти зміну» |
| action.overwrite-shift | Перезаписати зміну | danger variant |
| status.live | Наживо | ConnectionBadge, green dot |
| status.updated | Оновлено {HH:MM} | ConnectionBadge fallback |
| status.offline | Немає зв'язку | ConnectionBadge error; replaces «⚠️ Втрачено зв'язок із сервером.» |
| status.shift-draft | Зміна: чернетка | foreman sticky bar chip |
| status.shift-closed | Зміна: закрита | foreman sticky bar chip |
| access.denied | Недостатньо прав | toast on failed permission gate (matches backend wording) |
| access.elite-switch | Доступ до Панелі керування | dossier Switch label |
| audit.grant-elite | Надав доступ до Панелі керування: {full_name} | AdminActionLog description |
| audit.revoke-elite | Відкликав доступ до Панелі керування: {full_name} | AdminActionLog description |
| audit.action-type | Доступ | AdminActionLog action_type for both |
| empty.generic | Даних поки немає | EmptyState default |
| empty.audit | Журнал порожній | ex «Історія порожня» |
| absence.sick | Лікарняний | chip, info tone |
| absence.vacation | Відпустка | chip, success tone |
| absence.personal | Відгул | chip, accent tone («За свій рахунок» stays only in AbsenceModal reason list) |
| absence.truancy | Прогул | chip, danger tone |
| worker.present | Присутній | ex «ПРИСУТНІЙ» — chips are sentence case |
| worker.absent | Відсутній | ex «ВІДСУТНІЙ» |

Overline labels (StatCard, table headers) are written in **sentence case in
JSX** — the `.overline` utility uppercases them via CSS. Never type an
ALL-CAPS string literal; the sweep bans new ones.

## 2. Frozen until Phase 7 (Russian-jargon registry)

These strings are display labels for English slug values, plus stored
`task_type` data values. Phases 0–6 carry them byte-identical. Phase 7 renames
them everywhere at once (code + DB), with expected counts.

| Frozen string | New string (Phase 7) | Sites (verified against the post-audit code, 2026-08) |
|---|---|---|
| Пайщик | Паяльщик | `core/schemas.py:12`, `lib/roles.ts:50,69` (SPECIALIZATIONS + ROLE_TRANSLATIONS — the audit consolidated the old per-screen copies here), `PrintPanel.tsx:20`, `PrintModal.tsx:75`, `TabletApp/screens/RoleSelectScreen.tsx:27`; tests: `lib/roles.test.ts:51,64`, `screens/screens.test.tsx:77`, `components/ui/primitives.test.tsx:84,90`, `api/staff.api.test.ts:26`, `widgets/SpecializationsPanel.test.tsx`, backend `tests/test_specializations.py:39` |
| Зварщик | Зварник | `PrintPanel.tsx:21`, `PrintModal.tsx:85`, `TabletApp/screens/RoleSelectScreen.tsx:36` |
| Сварщик | Зварник | `core/schemas.py:13`, `lib/roles.ts:51,70` |
| Упаковщик | Пакувальник | `core/schemas.py:15`, `lib/roles.ts:55,72` |
| Старший пайщик | Старший паяльщик | `core/schemas.py:21`, `lib/roles.ts:48`, `director_service.py:41`, `excel_service.py:82` |
| Старший сварщик | Старший зварник | `core/schemas.py:22`, `lib/roles.ts:49`, `director_service.py:42`, `excel_service.py:83` |
| Ст. пайщик | Ст. паяльщик | `lib/roles.ts:78` (compact ROLE_TRANSLATIONS row) |
| Ст. сварщик | Ст. зварник | `lib/roles.ts:79` |
| Пайщики | Паяльщики | `tabs/AttendanceTab.tsx:32` (macro-category label; `specs` slugs untouched) |
| Сварщики | Зварники | `tabs/AttendanceTab.tsx:33` |
| Пайка (task type, **stored in work_logs**) | Паяння | `database/models.py:51` (`TaskType.SOLDERING`), `types.ts:24`, `WorkLogsTab.tsx:70`, tests |
| Сварка (task type, **stored in work_logs**) | Зварювання | `database/models.py:52` (`TaskType.WELDING`), `types.ts:24`, `WorkLogsTab.tsx:71`, tests |
| Пайка (1 шт) / Сварка (1 шт) | Паяння (1 шт) / Зварювання (1 шт) | `MobileAuth/components/StaffCard.tsx:8-9` rate labels |
| (Пайка/Сварка) | (Паяння/Зварювання) | `widgets/SalaryRatesPanel.tsx:64` high-rate hint |
| За 1 Пайку / За 1 Сварку | За 1 паяння / За 1 зварювання | `WorkerDossierModal.tsx:443,459` |
| ПАЙКА (worker tag) | ПАЯННЯ | `tabs/worklogs/WorkerPicker.tsx:5,21` (tag key AND its map key change together) |
| пайщик / сварщик (lowercase, **payroll classifier**) | see Phase 7 item 4 | `director_service.py:627` |

Deliberately **not** renamed: «Збірка» / «ЗБІРКА» / «Збірка (1 шт)» — a
defensible Ukrainian usage and a stored task_type value; renaming it buys no
language-policy compliance and doubles the data-migration surface. Also
untouched: `WorkerRole` enum values `welder`/`solderer`, every specialization
slug, and «Пайщик Тестовий»-style names inside backend tests (updated in
Phase 7 only where the assertion touches renamed values).

Also fixed in Phase 7 (Russian-adjacent, no data coupling):
`AuthForms.tsx:142` placeholder «Іванов Іван Іванович» → «Іваненко Іван».
(The legacy-Russian «Telegram не привязан» match in `useForemanLogin.ts` is
already gone — the audit's F-9 rework matches only «Telegram не прив'язано»,
line 91; nothing to do there.)
