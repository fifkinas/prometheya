# Canonical icon table

The **only** source of truth for lucide icon assignments. Phase files inline
extracts of these rows; on any discrepancy this file wins — that is a pack
bug: stop and report, do not improvise a different icon.

Rules: import from `lucide-react` (installed, no new dependency). Inline with
text: `size={16}`. Navigation / standalone actions: `size={20}`.
`strokeWidth={2}` everywhere (the default — omit the prop). Every icon is
`aria-hidden="true"` and sits next to a visible Ukrainian label; icon-only
buttons carry `aria-label`. Never mix an emoji and a lucide icon on one
screen.

| Meaning (Ukrainian label) | lucide component | Size | Replaces emoji | Used on |
|---|---|---|---|---|
| Огляд | `LayoutDashboard` | 20 | 📊 | Control Panel nav |
| Склад | `Package` | 20 | 📦 | Control Panel nav, Warehouse |
| HR-календар | `CalendarDays` | 20 | 📅 | Control Panel nav, HR |
| Батареї | `BatteryCharging` | 20 | 🔋 | Control Panel nav |
| Штат | `Users` | 20 | ➕ (tab), 👥 | Control Panel nav, staff cards |
| Друк | `Printer` | 20/16 | 🖨 🖨️ | nav, print buttons, print matrix |
| Журнал дій | `ShieldCheck` | 20 | 🛡️ | Control Panel nav, audit tab |
| Панель керування (button) | `SlidersHorizontal` | 16 | — | Foreman header |
| Панель бригадира (link) | `ClipboardCheck` | 16 | 📋 | Sidebar footer, MobileAuth sub_admin button |
| Зарплата | `Banknote` | 16 | 💰 | TopBar action, salary modal title |
| Вийти | `LogOut` | 16 | 🚪 | logout buttons (all screens) |
| Явка (foreman tab) | `ClipboardCheck` | 16 | 📋 | ForemanDashboard tabs |
| Виробіток (foreman tab) | `Hammer` | 16 | ⚙️ | ForemanDashboard tabs, ReadOnlyShift section |
| Зберегти | `Save` | 16 | 💾 | save buttons |
| Пошук | `Search` | 16 | 🔍 | search inputs (decorative prefix) |
| Фільтри | `SlidersHorizontal` | 16 | ⚙️ | AttendanceTab «Всі фільтри» chip |
| Інформація про працівника | `Info` | 16 | ℹ️ | AttendanceTab row icon-button |
| Працівник / профіль | `User` | 16/20 | 👤 👷 | audit rows, WorkerInfoModal, TV crew heading |
| Лідери | `Trophy` | 20 | 🏆 | TV leaderboard heading |
| Попередження / скарга | `AlertTriangle` | 16 | ⚠️ | ReadOnlyShift complaint, error banners |
| Закрити | `X` | 16 | ✕ ❌ | close buttons (non-Modal chrome) |
| Успіх | `CheckCircle2` | 20 | ✅ | ForemanConfirm success state |
| Помилка | `XCircle` | 20 | ❌ | ForemanConfirm error state |
| Заблоковано | `Ban` | 20 | 🚫 | ForemanConfirm denied state (audit F-9) |
| Запит на вхід | `ShieldQuestion` | 20 | 🔐 | ForemanConfirm prompt |
| Довідник посад | `Briefcase` | 16 | 🧰 | SpecializationsPanel header (audit D-5) |
| Видалити | `Trash2` | 16 | 🗑️ | delete buttons |
| Редагувати | `Pencil` | 16 | ✏️ | WarehouseTab edit icon-button |
| Прихід (склад) | `ArrowDownToLine` | 16 | 📥 + | warehouse IN buttons/modal |
| Видача (склад) | `ArrowUpFromLine` | 16 | 📤 − | warehouse OUT buttons/modal |
| Телефон / Telegram-застосунок | `Smartphone` | 16 | 📱 | ForemanLogin links |
| Telegram Web | `Globe` | 16 | 🌐 | ForemanLogin links |
| Розсилка | `Megaphone` | 16 | 📢 📨 | broadcast card |
| Колонки (динамік) | `Volume2` | 16 | 🔊 | broadcast card |
| Стелс-режим | `EyeOff` | 16 | 🕵️‍♂️ 👁️‍🗨️ | dossier switch, stealth section |
| Досьє / документ | `FileText` | 16 | 📋 (report) | ReadOnlyShift header, dossier title |
| Динаміка / графік | `TrendingUp` | 16 | 📈 📊 | phases chart heading, analytics |
| Ставки / фінанси | `Wallet` | 16 | 💳 💰 | rates cards |
| Час / очікування | `Clock` | 16 | ⏳ | pending states (prefer `Spinner`) |
| Календарна дата | `CalendarDays` | 16 | 📅 | date-scoped headings |
| Тема (перемикач) | uses existing `ThemeToggle` glyphs `☀ ☾ ⌾` | — | — | keep as-is (text glyphs, not emoji) |

**Status chips get dots, not icons.** Live/status indication (Наживо,
ПРАЦЮЄ, shift status, ЗБЕРЕЖЕНО/ВІДКРИТО/НЕ ПОЧИНАВ) renders a 6 px
`rounded-full` dot in the status token color plus the text label — never ✅
✍️ 🔴 and never a lucide glyph.

**Trend glyphs** `▲`/`▼` in the worker cabinet stat cards are typographic
characters, not emoji — they stay (recolored by tone token).

**Data-borne emoji** (🏥 🌴 🚫 inside `REASON_LABELS` in
`director.utils.ts:5-10`; the `personal` row is already emoji-free) are
removed in Phase 3 when the reason chips move to tone-token chips: labels
become plain «Лікарняний», «Відпустка», «Відгул», «Прогул».
