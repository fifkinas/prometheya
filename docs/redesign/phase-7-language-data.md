# Phase 7 — Language data migration (RU jargon → Ukrainian)

**Goal:** eliminate the Russian-jargon vocabulary in one atomic change:
display labels, the payroll classifier, the priority maps, the stored
`task_type` values, and any legacy specialization rows — DB and code in the
same deploy. This phase is **payroll-sensitive**: the salary export
classifies rates off these strings.

Load: `conventions.md`, this file, `reference/strings.md` §2 (the authority
for every old→new pair — apply it verbatim).

**Why last:** phases 0–6 carried these strings byte-identical (conventions
§5), so this phase is a clean grep-driven rename with exact expected counts.
It depends only on Phase 1 (nothing visual).

Files touched — Backend edited: `core/schemas.py`,
`database/models.py`, `services/director_service.py`,
`services/excel_service.py`, `tests/*` (listed hits), one new migration.
Frontend edited: `lib/roles.ts` (+ `lib/roles.test.ts`), `types.ts`,
`api/foreman.api.test.ts`, `api/staff.api.test.ts`,
`tabs/{AttendanceTab,WorkLogsTab}.tsx`, `tabs/worklogs/WorkerPicker.tsx`,
`MobileAuth/components/{PrintModal,StaffCard}.tsx`,
`features/staff/PrintPanel.tsx`, `TabletApp/screens/RoleSelectScreen.tsx`
(+ `TabletApp/screens/screens.test.tsx`), `sections/WorkerDossierModal.tsx`,
`sections/widgets/{SalaryRatesPanel.tsx,SpecializationsPanel.test.tsx}`,
`components/ui/primitives.test.tsx`,
`features/auth/components/AuthForms.tsx`.

---

## 1. The mapping (from strings.md §2 — restated)

Display labels: Пайщик→Паяльщик · Сварщик/Зварщик→Зварник ·
Упаковщик→Пакувальник · Старший пайщик→Старший паяльщик ·
Старший сварщик→Старший зварник · Ст. пайщик→Ст. паяльщик ·
Ст. сварщик→Ст. зварник · Пайщики→Паяльщики · Сварщики→Зварники.
Task types (**stored data**): Пайка→Паяння · Сварка→Зварювання.
Untouched: «Збірка» family, all English slugs, `WorkerRole` enum values.

## 2. Backend code

1. `core/schemas.py` `ROLE_TRANSLATIONS`: apply the label mapping to the
   **values** (keys are slugs — untouched). 5 lines change
   (`solderer`, `welder`, `packer`, `senior_solderer`, `senior_welder`).
2. `database/models.py` `TaskType`:

```python
class TaskType(str, enum.Enum):
    SOLDERING = "Паяння"
    WELDING = "Зварювання"
    ASSEMBLY = "Збірка"
```

3. `services/director_service.py` — `ROLE_PRIORITY` keys (lines ~41–48):
   the four renamed keys get the new labels («Старший паяльщик»,
   «Старший зварник», «Паяльщик», «Зварник», «Пакувальник»); same in
   `services/excel_service.py` (~82–89). These maps key off the
   *translated* labels, so they must move with `ROLE_TRANSLATIONS` — same
   commit.
4. **Payroll classifier** `director_service.py:627` — OLD:

```python
        rate = rate_high if "пайщик" in spec.lower() or "сварщик" in spec.lower() else rate_low
```

   NEW (marker constant at module level, beside `ROLE_PRIORITY`):

```python
# High-rate specializations, matched on the translated label. Substrings so
# that «Старший …» variants qualify too — exactly the old behavior.
HIGH_RATE_MARKERS = ("паяльщик", "зварник")
```

```python
        rate = rate_high if any(m in spec.lower() for m in HIGH_RATE_MARKERS) else rate_low
```

   ⚠ Verify before committing: confirm `spec` at that line is the
   *translated* label (trace `records[0]["spec"]` upstream); if it turns out
   to be a raw slug, use `("solderer", "welder")` markers instead and say so
   in the summary. The Excel «Спеціалізація» column (line ~638) prints the
   same value — after this phase it must print Ukrainian; that is the check.
5. The docstring at `director_service.py:300` («"Пайка"/"Сварка"/"Збірка"»)
   → new values (comment only).
6. **Specializations dictionary (audit W-4/D-5) — no backend code change
   needed.** `GET /api/v1/admin/specializations` labels seeded slug codes
   through `ROLE_TRANSLATIONS` (`_spec_label` in `api/routers/admin.py`), so
   item 1 renames those labels automatically; director-created posts store
   their Ukrainian name as the code and are untouched. Only the migration
   (§3) touches dictionary *rows*: it drops legacy-captured Russian codes.

## 3. Migration (data repair, house style, one file)

```bash
cd Backend && alembic heads   # → down_revision
alembic revision -m "ukrainian labels for task types and legacy specializations"
```

```python
def upgrade() -> None:
    # work_logs.task_type holds the TaskType string values; rename in place.
    # Idempotent — re-running matches zero rows.
    op.execute("UPDATE work_logs SET task_type = 'Паяння' WHERE task_type = 'Пайка'")
    op.execute("UPDATE work_logs SET task_type = 'Зварювання' WHERE task_type = 'Сварка'")

    # Legacy workers rows that predate the slug system may hold raw Russian
    # labels in specialization. Normalize them to slugs — the code path is
    # slug → ROLE_TRANSLATIONS → label, so slugs are the canonical storage.
    op.execute("UPDATE workers SET specialization = 'solderer' WHERE specialization = 'Пайщик'")
    op.execute("UPDATE workers SET specialization = 'welder' WHERE specialization IN ('Сварщик', 'Зварщик')")
    op.execute("UPDATE workers SET specialization = 'packer' WHERE specialization = 'Упаковщик'")
    op.execute("UPDATE workers SET specialization = 'senior_solderer' WHERE specialization = 'Старший пайщик'")
    op.execute("UPDATE workers SET specialization = 'senior_welder' WHERE specialization IN ('Старший сварщик', 'Ст. сварщик')")

    # The specializations dictionary (c9d5e7f3a8b2) captured any legacy value
    # it found in workers.specialization as a retired row — including the raw
    # Russian labels just normalized above. Those codes now reference nobody
    # and can never be legitimately re-created; drop them. Seeded slug codes
    # and director-created Ukrainian posts are untouched.
    op.execute(
        "DELETE FROM specializations WHERE code IN "
        "('Пайщик', 'Сварщик', 'Зварщик', 'Упаковщик', "
        "'Старший пайщик', 'Старший сварщик', 'Ст. сварщик')"
    )


def downgrade() -> None:
    op.execute("UPDATE work_logs SET task_type = 'Пайка' WHERE task_type = 'Паяння'")
    op.execute("UPDATE work_logs SET task_type = 'Сварка' WHERE task_type = 'Зварювання'")
    # The specialization normalization and the dictionary-row cleanup are
    # repairs; they do not un-repair.
```

Check first whether the `work_logs` task column is literally `task_type`
(grep the model) — adjust the column name if the model says otherwise.
If `check_migration_repairs.py` seeds task_type values, update its seed data
expectations in the same commit.

## 4. Frontend code (grep-driven; expected counts from strings.md §2)

1. `types.ts:24` — `TASK_TYPES = ['Паяння', 'Зварювання', 'Збірка'] as const;`
   (the derived union follows; the comment on line 26 updates).
2. `tabs/WorkLogsTab.tsx:70-71` — `setTaskType('Паяння')` /
   `setTaskType('Зварювання')` (auto-select lines).
   `tabs/worklogs/WorkerPicker.tsx:5,21` — `WORKER_TAGS`: `'ПАЙКА'` →
   `'ПАЯННЯ'` **and** the tag→slug map key `ПАЙКА: 'solderer'` →
   `ПАЯННЯ: 'solderer'` (they change together or the tag filter dies —
   `ЗВАРЮВАННЯ` is already Ukrainian).
3. **`lib/roles.ts` — the single role-label module (audit A-34).** Apply the
   §1 mapping to label strings only (values/slugs untouched):
   `SPECIALIZATIONS` rows for `senior_solderer`, `senior_welder`,
   `solderer`, `welder`, `packer` (~lines 48-55) and `ROLE_TRANSLATIONS`
   values for the same five slugs, where the senior rows are the compact
   «Ст. пайщик» → «Ст. паяльщик» / «Ст. сварщик» → «Ст. зварник» forms
   (~lines 69-79). The screens that used to carry private copies
   (director.utils, useForemanDashboard, ReadOnlyShift, AdminDashboard)
   all import from here now — this one edit renames them everywhere,
   `ASSIGNABLE_SPECIALIZATIONS` included (labels are derived).
4. Remaining literal sites — apply §1 verbatim:
   `tabs/AttendanceTab.tsx:32-33` macro-category labels («Пайщики» →
   «Паяльщики», «Сварщики» → «Зварники»; the `specs` slug arrays stay);
   `features/staff/PrintPanel.tsx:20-21` and
   `MobileAuth/components/PrintModal.tsx:75,85` print-role labels;
   `TabletApp/screens/RoleSelectScreen.tsx:27,36` kiosk role buttons;
   `MobileAuth/components/StaffCard.tsx:8-9` rate labels («Паяння (1 шт)» /
   «Зварювання (1 шт)»); `sections/WorkerDossierModal.tsx:443,459`
   («За 1 паяння», «За 1 зварювання»);
   `sections/widgets/SalaryRatesPanel.tsx:64` («(Паяння/Зварювання)»).
5. `AuthForms.tsx:142` placeholder → «Іваненко Іван».
6. Frontend tests carrying frozen strings — update fixture and expectation
   together: `api/foreman.api.test.ts` task-type fixtures → «Паяння»;
   `lib/roles.test.ts` (`normalizeRoleKey('Паяльщик')` → `'solderer'` and
   the `getRoleLabel` round-trip); `TabletApp/screens/screens.test.tsx:77`
   kiosk role-button name; `components/ui/primitives.test.tsx:84,90` Select
   fixture label; `api/staff.api.test.ts:26` and
   `sections/widgets/SpecializationsPanel.test.tsx` dictionary labels —
   these last two mock the *backend* translation this phase renames in
   `core/schemas.py`, so they change in the same commit.

## 5. Backend tests

Update fixtures/assertions that carry renamed values (from the grep
inventory): `test_excel_service.py` («Спеціалізація»: «Паяльщик», «Тип
роботи»: «Паяння»), `test_daily_export.py`, `test_shift_close.py`,
`test_shift_ownership.py`, `test_worker_removal.py`,
`test_weekly_defect_report.py` (`task_type=` fixtures → «Паяння»),
`test_specializations.py:39` (the seeded-list assertion
`by_value.get("solderer") == "Пайщик"` → «Паяльщик»). Names like
«Пайщик Тестовий» → «Паяльщик Тестовий» only where an assertion
round-trips the string.

Add one regression test (payroll is the risk):

```python
def test_salary_rate_classification_ukrainian_labels():
    # Solderers/welders (incl. seniors) get rate_high; everyone else rate_low.
    assert all(m in ROLE_TRANSLATIONS["solderer"].lower() for m in ["паяльщик"])
    for slug, expect_high in [("solderer", True), ("welder", True),
                              ("senior_solderer", True), ("senior_welder", True),
                              ("packer", False), ("handyman", False)]:
        label = ROLE_TRANSLATIONS[slug].lower()
        assert any(m in label for m in HIGH_RATE_MARKERS) is expect_high
```

## 6. Definition of Done

```bash
cd Backend && python -m pytest && python scripts/check_migration_repairs.py
cd ../Frontend && npm run lint && npm test && npm run build

# Zero Russian jargon anywhere (code + docs pack excluded):
grep -rnE "Пайщик|Сварщик|Зварщик|Упаковщик|Сварка|пайщик|сварщик" \
    ../Backend --include="*.py" | grep -v alembic/versions   # 0 (migration keeps old words in WHERE clauses)
grep -rnE "Пайщик|Сварщик|Зварщик|Упаковщик|Сварка" src/     # 0
grep -rn "'Пайка'" src/ ../Backend --include="*.py" --include="*.ts" --include="*.tsx" | grep -v alembic  # 0
```

Manual (the payroll check, non-negotiable): on a dev DB with seeded shifts,
run the salary export for a period containing a solderer and a handyman —
the solderer row shows «Паяльщик» and the high rate, the handyman the low
rate; totals match the same export produced on the pre-migration code for
identical data. Excel timesheet opens with «Тип роботи» = «Паяння» /
«Зварювання». Foreman WorkLogs tag «ПАЯННЯ» still filters solderers.

### Done

This is the final phase. Tick the last README checkbox; the pack's global
promise now holds: zero Russian, zero emoji-icons, one design system.
