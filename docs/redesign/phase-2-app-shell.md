# Phase 2 — App shell

**Goal:** one management chrome — sidebar (desktop), icon rail (tablet),
top-bar tab strip (phone) — adopted by the Control Panel, Warehouse and HR.
Plus the `features/control-panel/` file moves and the ConnectionBadge.
No content redesign inside sections yet (Phase 3).

Load: `conventions.md`, this file, `reference/icons.md`,
`reference/strings.md` §1.

Files touched — created:
`Frontend/src/components/layout/{AppShell,Sidebar,TopBar,PageHeader}.tsx`,
`Frontend/src/components/ui/ConnectionBadge.tsx`. Moved: see item 4.
Edited: `components/ui/index.ts`, `features/control-panel/ControlPanel.tsx`
(ex-DirectorDashboard), `WarehouseApp.tsx`, `HRDashboardDirect.tsx`,
`App/App.tsx` (lazy import paths only).

---

## 1. Nav model

```ts
// components/layout/types.ts
import type { LucideIcon } from 'lucide-react';

export interface NavItem {
    id: string;
    label: string;          // Ukrainian, from reference/strings.md
    icon: LucideIcon;
    permission?: string;    // hidden without it (server still enforces)
}
```

Control Panel nav config (lives in `ControlPanel.tsx`; icons per icons.md):

| id | label | icon | permission |
|---|---|---|---|
| main | Огляд | LayoutDashboard | view_all_logs |
| warehouse | Склад | Package | view_all_logs |
| hr | HR-календар | CalendarDays | view_all_logs |
| batteries | Батареї | BatteryCharging | view_all_logs |
| staff | Штат | Users | register_workers |
| print | Друк | Printer | print_labels |
| audit | Журнал | ShieldCheck | manage_system |

An elite foreman therefore sees everything except Журнал; write actions
inside Склад additionally require `manage_warehouse` (Phase 3 hides them).

## 2. Layout components (full listings)

`components/layout/Sidebar.tsx`:

```tsx
import { ClipboardCheck, LogOut } from 'lucide-react';
import { useNavigate } from 'react-router-dom';

import { ThemeToggleButton } from '@/components/ui';
import type { NavItem } from './types';

interface SidebarProps {
    nav: NavItem[];
    active: string;
    onSelect: (id: string) => void;
    userName: string;
    roleLabel: string;
    onLogout: () => void;
    permissions: string[];
}

/**
 * ≥1024: 240px rail with labels. 768–1023: 64px icon rail (labels hidden,
 * title attr carries them). <768: not rendered — TopBar's tab strip takes
 * over. The permission filter hides sections the session may not open; the
 * server still enforces on every request.
 */
export default function Sidebar({ nav, active, onSelect, userName, roleLabel, onLogout, permissions }: SidebarProps) {
    const navigate = useNavigate();
    const visible = nav.filter((item) => !item.permission || permissions.includes(item.permission));

    return (
        <aside className="hidden md:flex md:w-16 lg:w-60 shrink-0 flex-col border-r border-line bg-surface">
            <div className="px-3 py-5 lg:px-5">
                <span className="hidden lg:block text-base font-semibold tracking-tight text-ink">Прометея</span>
                <span className="lg:hidden block text-center text-base font-semibold text-accent-text" aria-hidden="true">П</span>
            </div>

            <nav aria-label="Розділи панелі" className="flex flex-1 flex-col gap-1 px-2 lg:px-3">
                {visible.map(({ id, label, icon: Icon }) => {
                    const selected = id === active;
                    return (
                        <button
                            key={id}
                            title={label}
                            aria-current={selected ? 'page' : undefined}
                            onClick={() => onSelect(id)}
                            className={`flex items-center gap-3 rounded-md px-3 py-2.5 text-sm font-semibold transition-colors duration-100 ${
                                selected
                                    ? 'bg-accent/10 text-accent-text'
                                    : 'text-ink-muted hover:bg-surface-hover hover:text-ink'
                            }`}
                        >
                            <Icon size={20} aria-hidden="true" className="shrink-0" />
                            <span className="hidden lg:inline">{label}</span>
                        </button>
                    );
                })}
            </nav>

            <div className="flex flex-col gap-1 border-t border-line p-2 lg:p-3">
                <button
                    title="Панель бригадира"
                    onClick={() => navigate('/foreman-dashboard')}
                    className="flex items-center gap-3 rounded-md px-3 py-2.5 text-sm font-semibold text-ink-muted transition-colors duration-100 hover:bg-surface-hover hover:text-ink"
                >
                    <ClipboardCheck size={20} aria-hidden="true" className="shrink-0" />
                    <span className="hidden lg:inline">Панель бригадира</span>
                </button>
                <div className="hidden lg:flex items-center justify-between gap-2 px-3 py-2">
                    <div className="min-w-0">
                        <div className="truncate text-sm font-semibold text-ink">{userName}</div>
                        <div className="overline">{roleLabel}</div>
                    </div>
                    <ThemeToggleButton />
                </div>
                <button
                    title="Вийти"
                    onClick={onLogout}
                    className="flex items-center gap-3 rounded-md px-3 py-2.5 text-sm font-semibold text-ink-muted transition-colors duration-100 hover:bg-surface-hover hover:text-danger"
                >
                    <LogOut size={20} aria-hidden="true" className="shrink-0" />
                    <span className="hidden lg:inline">Вийти</span>
                </button>
            </div>
        </aside>
    );
}
```

`components/layout/TopBar.tsx`:

```tsx
import type { ReactNode } from 'react';

import { Tabs } from '@/components/ui';
import type { NavItem } from './types';

interface TopBarProps {
    title: string;
    actions?: ReactNode;
    /** Phone fallback nav (<768): rendered as a scrollable tab strip. */
    nav?: NavItem[];
    active?: string;
    onSelect?: (id: string) => void;
    permissions?: string[];
}

export default function TopBar({ title, actions, nav, active, onSelect, permissions = [] }: TopBarProps) {
    const visible = (nav ?? []).filter((item) => !item.permission || permissions.includes(item.permission));

    return (
        <header className="sticky top-0 z-10 border-b border-line bg-surface/90 backdrop-blur">
            <div className="flex h-14 items-center justify-between gap-3 px-4 lg:px-6">
                <h1 className="truncate text-xl font-semibold tracking-tight text-ink">{title}</h1>
                <div className="flex shrink-0 items-center gap-2">{actions}</div>
            </div>
            {visible.length > 0 && active && onSelect && (
                <div className="px-3 pb-2 md:hidden">
                    <Tabs
                        tabs={visible.map(({ id, label }) => ({ id, label }))}
                        active={active}
                        onChange={onSelect}
                    />
                </div>
            )}
        </header>
    );
}
```

`components/layout/AppShell.tsx`:

```tsx
import type { ReactNode } from 'react';

import Sidebar from './Sidebar';
import TopBar from './TopBar';
import type { NavItem } from './types';

interface AppShellProps {
    nav: NavItem[];
    active: string;
    onSelect: (id: string) => void;
    title: string;
    actions?: ReactNode;
    userName: string;
    roleLabel: string;
    onLogout: () => void;
    permissions: string[];
    children: ReactNode;
}

export default function AppShell(props: AppShellProps) {
    const { nav, active, onSelect, title, actions, userName, roleLabel, onLogout, permissions, children } = props;
    return (
        <div className="flex min-h-screen w-full bg-canvas text-ink">
            <Sidebar
                nav={nav} active={active} onSelect={onSelect}
                userName={userName} roleLabel={roleLabel}
                onLogout={onLogout} permissions={permissions}
            />
            <div className="flex min-w-0 flex-1 flex-col">
                <TopBar
                    title={title} actions={actions}
                    nav={nav} active={active} onSelect={onSelect} permissions={permissions}
                />
                <main className="animate-rise flex-1 px-4 py-4 lg:px-6 lg:py-6">{children}</main>
            </div>
        </div>
    );
}
```

Note: `App.tsx` already wraps routes in one `<main>`; using `<main>` here
would create a second landmark. **Change the inner element to `<div>` and
keep `App.tsx`'s `<main>`** — or move the landmark. Decision: keep
`App.tsx`'s `<main>`, use `<div>` in AppShell (edit the listing accordingly —
this is the one sanctioned deviation, noted so Lighthouse's
`landmark-one-main` stays green).

`components/layout/PageHeader.tsx` (for non-shell pages; adopted in Phase 4/5):

```tsx
import type { ReactNode } from 'react';

export default function PageHeader({ title, actions }: { title: string; actions?: ReactNode }) {
    return (
        <div className="mb-4 flex items-center justify-between gap-3">
            <h1 className="truncate text-xl font-semibold tracking-tight text-ink">{title}</h1>
            <div className="flex shrink-0 items-center gap-2">{actions}</div>
        </div>
    );
}
```

## 3. ConnectionBadge (`components/ui/ConnectionBadge.tsx`, barrel-exported)

```tsx
interface ConnectionBadgeProps {
    isLive: boolean;
    isError: boolean;
    updatedAt: number | undefined; // dataUpdatedAt from the dashboard query
}

/** Surfaces what useDashboardChannel/useDirectorData already know. */
export function ConnectionBadge({ isLive, isError, updatedAt }: ConnectionBadgeProps) {
    if (isError) {
        return (
            <span className="flex items-center gap-1.5 text-sm font-semibold text-danger" role="status">
                <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-danger" />
                Немає зв'язку
            </span>
        );
    }
    if (isLive) {
        return (
            <span className="flex items-center gap-1.5 text-sm font-semibold text-success" role="status">
                <span aria-hidden="true" className="h-1.5 w-1.5 animate-pulse rounded-full bg-success" />
                Наживо
            </span>
        );
    }
    const time = updatedAt
        ? new Date(updatedAt).toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit' })
        : '—';
    return (
        <span className="flex items-center gap-1.5 text-sm text-ink-subtle" role="status">
            <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-line-strong" />
            Оновлено {time}
        </span>
    );
}
```

(`animate-pulse` is opacity-only and frozen by the global reduced-motion
kill — allowed infinite animation, conventions §3/§6.)

## 4. File moves (separate commits, `git mv`, zero logic edits)

```bash
cd Frontend/src
git mv TabletApp/components/DirectorDashboard.tsx features/control-panel/ControlPanel.tsx
git mv TabletApp/components/director features/control-panel/sections
```

Then, in a **second** commit, fix imports only:
- inside `ControlPanel.tsx`: `@/TabletApp/components/director/...` →
  `@/features/control-panel/sections/...`; rename the exported component
  `DirectorDashboard` → `ControlPanel`.
- inside `sections/*`: self-referencing `@/TabletApp/components/director/...`
  imports → `@/features/control-panel/sections/...`.
- `App/App.tsx`: lazy import → `import('@/features/control-panel/ControlPanel.tsx')`,
  binding renamed `ControlPanel`; route element `<ControlPanel />`.
- `MobileAuth/MobileAuth.tsx` and any other importer: grep
  `TabletApp/components/director` and `DirectorDashboard` → 0 after fixes.

`directorKeys`, `director.api.ts`, and backend paths do **not** move or
rename (conventions §6).

## 5. Shell adoption

`ControlPanel.tsx` — the header (`<header …>` block), the `Tabs` strip, and
the «⚠️/Немає зв'язку» error line are deleted; the render becomes:

```tsx
<AppShell
    nav={NAV}
    active={activeTab}
    onSelect={(id) => setActiveTab(id as TabId)}
    title={NAV.find((n) => n.id === activeTab)?.label ?? 'Панель керування'}
    actions={
        <>
            <ConnectionBadge isLive={isLive} isError={isError} updatedAt={dataUpdatedAt} />
            {activeTab === 'main' && permissions.includes('download_excel') && (
                <Button variant="secondary" size="sm" onClick={() => setShowSalaryModal(true)}>
                    <Banknote size={16} aria-hidden="true" />
                    Зарплата
                </Button>
            )}
        </>
    }
    userName={/* from session/staff data; fallback '' */}
    roleLabel={role === 'director' ? 'Директор' : role === 'super_admin' ? 'Керівник' : 'Бригадир'}
    onLogout={handleLogout}
    permissions={permissions}
>
    {/* existing TabPanel blocks, unchanged this phase */}
</AppShell>
```

(`isLive` comes from `useDirectorData`'s return; `dataUpdatedAt` from the
same query result; `permissions`/`role` from `useManagementSession` — Phase 1.)
The `usePersistentState('director_active_tab')` key stays (stored UI state
survives the rename). If the persisted value is a tab the user may no longer
see, fall back to the first visible nav item.

`WarehouseApp.tsx` — wrap in the same AppShell with a one-item nav
(`[{ id: 'warehouse', label: 'Склад', icon: Package }]`), title «Склад»
(replaces «СКЛАД 2.0»), search input moved into the TopBar `actions`.

`HRDashboardDirect.tsx` — AppShell with
`[{ id: 'hr', label: 'HR-календар', icon: CalendarDays }]`, title
«HR-календар» (replaces «HR-ПАНЕЛЬ»); logout via the sidebar; delete the
local header.

## 6. Definition of Done

```bash
cd Frontend && npm run lint && npm test && npm run build
grep -rn "TabletApp/components/director" src/   # 0
grep -rn "DirectorDashboard" src/               # 0
grep -rn "КОМАНДНИЙ ЦЕНТР\|СКЛАД 2.0\|HR-ПАНЕЛЬ" src/   # 0
```

Lighthouse: `/control-panel`, `/warehouse`, `/hr-dashboard` (A11y 100 — check
`landmark-one-main` specifically). Visual: sidebar at 1440, icon rail at 820,
top-bar tabs at 390; theme toggle works from the sidebar; keyboard-only pass
through the nav.

### Handoff

Phase 3 assumes: AppShell/Sidebar/TopBar/ConnectionBadge exist;
`features/control-panel/{ControlPanel.tsx,sections/}` is the layout;
section visibility is permission-driven.
