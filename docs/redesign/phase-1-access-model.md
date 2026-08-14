# Phase 1 — Control Panel access model

**Goal:** «Панель керування» replaces the director/foreman navigation split.
One new permission (`access_control_panel`), one new column
(`workers.is_elite`), permissions carried in both session responses, a
permission-driven route gate, the foreman-header button for elite users, and
the route rename `/director` → `/control-panel` (redirect kept). Server-side
enforcement; hiding buttons is UX only.

Load: `conventions.md`, this file, `reference/strings.md` §1.

Files touched — Backend edited: `core/security.py`,
`api/routers/websocket.py`, `api/routers/foreman.py`, `api/routers/auth.py`,
`api/routers/admin.py`, `services/admin_service.py`, `database/models.py`,
`tests/test_permissions.py`, `tests/test_auth_security.py` (+ one new
migration under `alembic/versions/`). Frontend edited: `api/foreman.api.ts`,
`api/admin.api.ts`, `features/auth/hooks/` (new `useManagementSession.ts`),
`App/App.tsx`, `TabletApp/components/ForemanDashboardDirect.tsx`,
`ForemanDashboard.tsx`, `DirectorDashboard.tsx`, `HRDashboardDirect.tsx`,
`WarehouseApp.tsx`, `director/WorkerDossierModal.tsx`, `api/queryKeys.ts`.

---

## 1. Permission + resolver (`Backend/core/security.py`)

Edit — in `class Permission(str, Enum)`, after the line
`MANAGE_SYSTEM = "manage_system"` add:

```python
    # Opens the Control Panel («Панель керування») route. Granted by role to
    # super_admin/director and per-person via workers.is_elite — the "elite
    # foreman" mechanism. Deliberately NOT bundled into MANAGE_SYSTEM: an
    # elite foreman may open the panel yet still cannot touch the audit log
    # or system settings.
    ACCESS_CONTROL_PANEL = "access_control_panel"
```

Edit — in `ROLE_PERMISSIONS`, append `Permission.ACCESS_CONTROL_PANEL` to the
permission lists of **`super_admin` and `director` only**. (Tripwire:
`test_permissions.py`'s MANAGE_SYSTEM holder set must stay
`{"super_admin", "director"}` — untouched by this.)

Insert — directly after the `ROLE_PERMISSIONS` dict:

```python
def permissions_for(user: "Worker") -> list[Permission]:
    """The single place effective permissions are computed.

    Role grants + the per-person elite override. Every consumer — route
    guards, the WebSocket subscribe check, session responses — must call
    this rather than reading ROLE_PERMISSIONS, or the is_elite override
    silently stops applying there.
    """
    perms = list(ROLE_PERMISSIONS.get(user.system_role, []))
    if getattr(user, "is_elite", False) and Permission.ACCESS_CONTROL_PANEL not in perms:
        perms.append(Permission.ACCESS_CONTROL_PANEL)
    return perms
```

Edit — `RequirePermission.__call__`, OLD:

```python
    async def __call__(self, user: Worker = Depends(get_current_user)) -> Worker:
        user_permissions = ROLE_PERMISSIONS.get(str(user.system_role), [])
```

NEW:

```python
    async def __call__(self, user: Worker = Depends(get_current_user)) -> Worker:
        user_permissions = permissions_for(user)
```

Edit — `Backend/api/routers/websocket.py` (the dashboard-subscribe check
around line 43), OLD:

```python
    return Permission.VIEW_ALL_LOGS in ROLE_PERMISSIONS.get(worker.system_role, [])
```

NEW (adjust the import at the top of the file accordingly:
`from core.security import Permission, permissions_for`):

```python
    return Permission.VIEW_ALL_LOGS in permissions_for(worker)
```

Edit — `Backend/services/stats_service.py` (inside `get_worker_stats_data`,
~line 14; adjust the `core.security` import to bring in `permissions_for`),
OLD:

```python
        user_permissions = ROLE_PERMISSIONS.get(current_user.system_role, [])
```

NEW:

```python
        user_permissions = permissions_for(current_user)
```

Edit — `Backend/services/printer_service.py` (the print-for-someone-else
guard, ~line 168; same import adjustment), OLD:

```python
        allowed = ROLE_PERMISSIONS.get(current_user.system_role, [])
```

NEW:

```python
        allowed = permissions_for(current_user)
```

(These two guards gate on VIEW_ALL_LOGS, which `is_elite` does not grant —
behavior is unchanged today, but every consumer must go through
`permissions_for` or a future override silently stops applying there.)

DoD grep: `grep -rn "ROLE_PERMISSIONS.get" Backend --include="*.py"` →
matches only inside `permissions_for` (and tests).

## 2. Column (`Backend/database/models.py`)

In `class Worker`, directly after the `is_hidden` column line, add:

```python
    # Per-person Control Panel access override («елітний бригадир»).
    # Role-based access lives in ROLE_PERMISSIONS; this is the exception
    # switch a director flips in the worker dossier. Same NOT NULL +
    # server_default pattern as is_hidden — a nullable boolean here would
    # resurrect the NULL-rows bug documented above.
    is_elite = Column(Boolean, default=False, server_default="false", nullable=False)
```

## 3. Migration

```bash
cd Backend && alembic heads   # note the current head — it becomes down_revision
                              # (c9d5e7f3a8b2 as of the 2026-08 audit closeout; trust alembic, not this note)
alembic revision -m "add workers.is_elite"
```

Body of the generated file (house style of `7cb62549afdc`; keep the generated
`revision`, set `down_revision` to the head you noted):

```python
def upgrade() -> None:
    # IF NOT EXISTS + backfill-before-NOT-NULL: same defensive pattern as
    # password_hash/is_hidden — production drifted from the models before
    # alembic existed, so assume nothing.
    op.execute("ALTER TABLE workers ADD COLUMN IF NOT EXISTS is_elite BOOLEAN")
    op.execute("UPDATE workers SET is_elite = false WHERE is_elite IS NULL")
    op.alter_column(
        'workers', 'is_elite',
        existing_type=sa.BOOLEAN(),
        server_default=sa.text('false'),
        nullable=False,
    )


def downgrade() -> None:
    op.drop_column('workers', 'is_elite')
```

Gate: `python scripts/check_migration_repairs.py` and `python -m pytest`
(schema-contract tests compare models to migrations — both changed together).

## 4. Session responses carry permissions

`Backend/api/routers/foreman.py` — `check_session`, OLD final return:

```python
    return {"status": "success", "worker_id": worker.unique_code, "role": worker.system_role}
```

NEW (import `permissions_for` from `core.security`):

```python
    return {
        "status": "success",
        "worker_id": worker.unique_code,
        "role": worker.system_role,
        "permissions": [p.value for p in permissions_for(worker)],
    }
```

`Backend/api/routers/auth.py` — the `/check` success return (~line 136; the
dict with `"worker_name"`, `"worker_id"`, `"role"`, `"has_tg"`), add the same
`"permissions": [p.value for p in permissions_for(worker)]` entry to the
dict. Login/register responses stay unchanged.

## 5. Elite toggle route + service + audit

`Backend/api/routers/admin.py` — add after the existing
`update_worker_specialization` route (PUT house style, body model beside the
other schemas in the router/schemas module):

```python
class EliteUpdate(BaseModel):
    is_elite: bool


@router.put("/worker/{worker_id}/elite")
async def update_worker_elite(worker_id: int, data: EliteUpdate, db: AsyncSession = Depends(get_db), current_user: Worker = Depends(RequirePermission(Permission.MANAGE_SYSTEM))):
    await admin_service.set_worker_elite(db, worker_id, data.is_elite, current_user)
    return {"status": "success"}
```

`Backend/services/admin_service.py` — add (modeled on the specializations
dictionary services in the same file; strings from `reference/strings.md`
§1). Error doctrine: raise the `core/errors.py` DomainError subclasses
(`NotFoundError` → 404, `ValidationError` → 422 via the central handlers in
`main.py`), and no try/except around the commit — `get_db` rolls back on
exception (audit A-30). `MANAGEMENT_ROLES` imports from `core.security`:

```python
async def set_worker_elite(db: AsyncSession, worker_id: int, is_elite: bool, current_user: Worker) -> None:
    res = await db.execute(select(Worker).where(Worker.id == worker_id))
    worker = res.scalar_one_or_none()
    if not worker:
        raise NotFoundError("Співробітника не знайдено")
    if worker.system_role not in MANAGEMENT_ROLES:
        # A plain worker has no management session to carry the permission —
        # the switch is only offered for management roles in the UI, and the
        # backend refuses it outright rather than storing a dead flag.
        raise ValidationError("Доступ до Панелі керування можна надати лише керівному складу")
    if worker.is_elite == is_elite:
        return

    worker.is_elite = is_elite
    verb = "Надав" if is_elite else "Відкликав"
    db.add(AdminActionLog(
        admin_name=current_user.full_name,
        action_type="Доступ",
        description=f"{verb} доступ до Панелі керування: {worker.full_name}",
    ))
    await db.commit()
```

## 6. Frontend session types + store rule

`Frontend/src/api/foreman.api.ts` — `checkSession` is zod-validated through
`SessionCheckSchema` (~line 70). Edit the schema, OLD:

```ts
export const SessionCheckSchema = z.object({
    status: z.string(),
    // Present only on success; the error answer carries `detail` instead.
    worker_id: z.string().optional(),
    role: z.string().optional(),
    detail: z.string().optional(),
});
```

NEW (`.optional()` so an old backend never blanks the gate — conventions §7):

```ts
export const SessionCheckSchema = z.object({
    status: z.string(),
    // Present only on success; the error answer carries `detail` instead.
    worker_id: z.string().optional(),
    role: z.string().optional(),
    permissions: z.array(z.string()).optional(),
    detail: z.string().optional(),
});
```

`Frontend/src/api/admin.api.ts` — `StaffMemberSchema`: add
`is_elite: z.boolean().optional(),` after the `is_hidden` line (optional →
an old backend never blanks the roster; `validate.ts` reports drift —
`is_hidden` itself stays required, its comment explains why).
Backend counterpart: add `"is_elite": getattr(w, "is_elite", False)` beside
`"is_hidden"` in the staff payload dict at
`Backend/services/admin_service.py:79`.

**Rule: permissions are never persisted.** They live in the session query
result only. Do not add a permissions field to `useAuthStore` — a stale
localStorage copy of an access list is how revocation stops working.

## 7. `useManagementSession` hook (new file)

`Frontend/src/features/auth/hooks/useManagementSession.ts` — full listing.
This generalizes the session-check/redirect logic currently inlined in
`ForemanDashboardDirect.tsx` (same toasts, same Telegram dialog) into the
gate used by every management route:

```ts
import { useEffect, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';

import { foremanApi } from '@/api/foreman.api';
import { useConfirm, useToast } from '@/components/ui';
import { foremanKeys } from '@/api/queryKeys';

/**
 * Cookie-based management gate. The backend decides; this hook only reads
 * the session's permissions and redirects with the backend's own message.
 * Re-listing roles on the frontend is the bug that once locked the director
 * out of /director — gate on permissions, never on role names.
 */
export function useManagementSession(requiredPermission?: string) {
    const navigate = useNavigate();
    const toast = useToast();
    const confirm = useConfirm();

    const { data, isLoading, isError } = useQuery({
        queryKey: foremanKeys.session(),
        queryFn: () => foremanApi.checkSession(),
        retry: false,
        // A kiosk left open all shift must not cache its way into looking
        // signed in after the cookie has expired.
        staleTime: 0,
        gcTime: 0,
    });

    const permissions = data?.permissions ?? [];
    const permitted =
        data?.status === 'success' &&
        (!requiredPermission || permissions.includes(requiredPermission));

    // Guards a StrictMode double-invoke and a refetch on window focus.
    const handledRef = useRef(false);

    useEffect(() => {
        if (isLoading || handledRef.current) return;

        if (isError) {
            handledRef.current = true;
            toast.error("Помилка зв'язку з сервером", 6000);
            navigate('/');
            return;
        }
        if (!data) return;
        if (permitted) return;

        handledRef.current = true;

        const reject = async () => {
            if (data.status === 'success') {
                // Authenticated but lacking the permission.
                toast.error('Недостатньо прав', 6000);
            } else if (data.detail?.includes('Telegram')) {
                const openBot = await confirm({
                    title: "Прив'яжіть Telegram",
                    message: "Панель керівника захищена другим фактором. Відкрийте бота й надішліть /start, щоб завершити прив'язку.",
                    confirmLabel: 'Відкрити бота',
                });
                if (openBot) {
                    window.location.href = 'https://t.me/prometeya_auth_Bot';
                    return;
                }
            } else {
                toast.error(data.detail || 'Недостатньо прав', 6000);
            }
            navigate('/');
        };

        void reject();
    }, [data, isLoading, isError, permitted, confirm, toast, navigate]);

    return {
        isLoading,
        isReady: permitted,
        workerId: data?.status === 'success' ? data.worker_id : null,
        role: data?.status === 'success' ? data.role : null,
        permissions,
    };
}
```

## 8. Route gates switch to the hook

- `ForemanDashboardDirect.tsx`: replace its inlined query + effect with
  `const s = useManagementSession();` (no permission — every management role
  may run a shift). Render `FullScreenLoader` until `s.isReady`; pass
  `foremanCode={s.workerId!}` and **`permissions={s.permissions}`** down to
  `ForemanDashboard`.
- `DirectorDashboard.tsx`: replace
  `useProtectedRoute(['super_admin'])` with
  `useManagementSession('access_control_panel')`; `adminCode` comes from
  `workerId`. (This also fixes the standing bug where the actual `director`
  role could not open its own dashboard.)
- `HRDashboardDirect.tsx`: `useProtectedRoute(['hr','super_admin'])` →
  `useManagementSession('view_all_logs')`.
- `WarehouseApp.tsx`: gate with `useManagementSession('view_all_logs')`; keep
  write buttons as-is this phase (permission-driven hiding lands in Phase 2's
  nav config).
- `useProtectedRoute` remains for the worker cabinet (`/`) only.

## 9. Foreman header button + route rename

`ForemanDashboard.tsx` — props gain `permissions: string[]`. The «Адмін»
button block is replaced (verbatim wording from strings.md; icon from
icons.md):

```tsx
{permissions.includes('access_control_panel') && (
    <Button variant="ghost" size="sm" onClick={() => navigate('/control-panel')}>
        <SlidersHorizontal size={16} aria-hidden="true" />
        Панель керування
    </Button>
)}
```

Non-elite foremen see no button at all — the panel must not tease a 403.

`App/App.tsx` — route edits:

```tsx
<Route path="/control-panel" element={<DirectorDashboard />} />
{/* Old bookmarks and muscle memory: the директор URL lives on as a redirect. */}
<Route path="/director" element={<Navigate to="/control-panel" replace />} />
```

`DirectorDashboard.tsx` — heading OLD `КОМАНДНИЙ ЦЕНТР` (post-Phase-0
casing may differ; anchor on the h1 content) → `Панель керування`; the
`👷 Бригадир`-derived button becomes
`<Button variant="ghost" size="sm" onClick={() => navigate('/foreman-dashboard')}>Панель бригадира</Button>`.
Internal navigations: grep `navigate('/director')` /  `to="/director"` across
`src/` → replace with `/control-panel` (known site: `ForemanDashboard`'s old
Адмін button, replaced above).

## 10. Dossier switch (elite grant UI)

`director/WorkerDossierModal.tsx` — add a Switch in the block next to the
existing «Стелс-режим» one, rendered only when the **viewer** may grant
(`canGrantElite` prop, wired from the Control Panel's
`permissions.includes('manage_system')`) and the target is management
(`MANAGEMENT_ROLES`-equivalent check by `system_role`):

```tsx
{canGrantElite && ['sub_admin', 'shift_supervisor', 'hr', 'director', 'super_admin'].includes(worker.system_role) && (
    <Switch
        checked={Boolean(worker.is_elite)}
        onChange={(next) => eliteMutation.mutate(next)}
        label="Доступ до Панелі керування"
        description="Елітний бригадир бачить панель, але не журнал дій і не системні налаштування"
    />
)}
```

Mutation: `api.put(\`/api/v1/admin/worker/${worker.id}/elite\`, { is_elite: next })`
in `admin.api.ts` (`setWorkerElite`), invalidating `directorKeys.dashboard`
and `staffKeys.roster()` on success (keys from `queryKeys.ts` only), error →
`toast.error(error.message)`.

## 11. Tests

Backend — `tests/test_permissions.py` add:

```python
def test_access_control_panel_holders():
    holders = {r for r, p in ROLE_PERMISSIONS.items() if Permission.ACCESS_CONTROL_PANEL in p}
    assert holders == {"super_admin", "director"}


def test_permissions_for_elite_override(make_worker_obj):
    # make_worker_obj: plain Worker instance factory; add one if absent.
    foreman = make_worker_obj(system_role="sub_admin", is_elite=False)
    assert Permission.ACCESS_CONTROL_PANEL not in permissions_for(foreman)
    foreman.is_elite = True
    assert Permission.ACCESS_CONTROL_PANEL in permissions_for(foreman)
```

`tests/test_auth_security.py` add route tests (fixtures per house style):
non-elite `sub_admin` PUT `/api/v1/admin/worker/{id}/elite` → 403; director →
200 and the target's `is_elite` flips and an `AdminActionLog` row with
`action_type == "Доступ"` exists; elite toggle on a `worker` role → 422;
`check-session` for an elite sub_admin includes `"access_control_panel"` in
`permissions`.

Frontend — new `useManagementSession.test.tsx`: permitted passes through;
`status: success` without the required permission → toast «Недостатньо прав»
+ redirect; error path redirects. `ForemanDashboard` test: button «Панель
керування» renders iff `permissions` contains `access_control_panel`.

## 12. Definition of Done

```bash
cd Backend && python -m pytest
python scripts/check_migration_repairs.py
cd Frontend && npm run lint && npm test && npm run build
grep -rn "ROLE_PERMISSIONS.get" ../Backend --include="*.py"   # only permissions_for + tests
grep -rn "useProtectedRoute(\[" src/                          # only the worker cabinet
grep -rn "'/director'" src/                                   # only the App.tsx redirect line
```

Manual: log in as director → old `/director` URL lands on `/control-panel`;
grant elite to a test foreman in the dossier → their panel shows the button
→ panel opens; revoke → next session check locks them out; Журнал shows both
audit entries. Lighthouse on `/control-panel` (renamed route).

### Handoff

Phase 2 assumes: `useManagementSession(permission)` exists and gates all
three management routes; session responses expose `permissions`;
`/control-panel` is the canonical URL; `StaffMember.is_elite` is available.
