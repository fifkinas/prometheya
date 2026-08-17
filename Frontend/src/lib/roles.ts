/**
 * The single source of truth for worker roles (audit A-34).
 *
 * Four screens used to carry private copies of these dictionaries, and the
 * copies had drifted: two sort-priority maps disagreed on which roles exist,
 * and `assembler` was spelled three different ways in Ukrainian. Role keys,
 * their labels and their roster sort order live only here now; screens keep
 * purely visual concerns (colors, filter chips) local, never the wording.
 */

// The ROLE_PRIORITY sort map that lived here is retired: roster order now
// ships from the backend as `spec_order` on each worker (the director's
// drag-order of «Довідник посад», services/spec_order.py). Call sites sort by
// `spec_order ?? 9999` — a frontend copy could only drift from the reports.

/** Every role the system knows, with its full Ukrainian label. */
export const SPECIALIZATIONS = [
    { value: '', label: 'Без посади' },
    { value: 'director', label: 'Директор' },
    { value: 'super_admin', label: 'Керівник' },
    { value: 'shift_supervisor', label: 'Керівник зміни' },
    { value: 'sub_admin', label: 'Бригадир' },
    { value: 'group_leader', label: 'Груп лідер' },
    { value: 'hr', label: 'HR-Менеджер' },
    { value: 'product_engineer', label: 'Продукт інженер' },
    { value: 'industrial_engineer', label: 'Індастріал інженер' },
    { value: 'senior_solderer', label: 'Старший паяльник' },
    { value: 'senior_welder', label: 'Старший зварник' },
    { value: 'solderer', label: 'Паяльник' },
    { value: 'welder', label: 'Зварник' },
    { value: 'assembler', label: 'Оператор позиції комплектування' },
    { value: 'preparator', label: 'Препаратор' },
    { value: 'feeder', label: 'Фідер' },
    { value: 'packer', label: 'Пакувальник' },
    { value: 'handyman', label: 'Різноробочий' },
    { value: 'trainee', label: 'Стажер' },
    // Ukrainian-coded dictionary posts: the stored value IS the label.
    { value: 'Стажер паяльщик', label: 'Стажер паяльщик' },
    { value: 'Стажер зварник', label: 'Стажер зварник' },
    { value: 'student', label: 'Студент' },
];

/**
 * Compact labels for dense foreman lists (worker rows, filter chips) — a
 * deliberate variant, not a stale copy of SPECIALIZATIONS: the foreman
 * screen has always said "Комплектувальник" where the admin dropdown says
 * "Оператор позиції комплектування". Unifying worker-visible wording is a
 * product decision; until it is made, both dictionaries stay.
 */
export const ROLE_TRANSLATIONS: Record<string, string> = {
    solderer: 'Паяльник',
    welder: 'Зварник',
    handyman: 'Різноробочий',
    packer: 'Пакувальник',
    preparator: 'Препаратор',
    feeder: 'Фідер',
    assembler: 'Комплектувальник',
    trainee: 'Стажер',
    // Without these the tablet's fallback would show a trainee solderer as
    // «Різноробочий» — the value doubles as its own compact label.
    'Стажер паяльщик': 'Стажер паяльщик',
    'Стажер зварник': 'Стажер зварник',
    student: 'Студент',
    senior_solderer: 'Ст. паяльник',
    senior_welder: 'Ст. зварник',
    group_leader: 'Груп лідер',
    shift_supervisor: 'Керівник зміни',
    director: 'Директор',
};

/**
 * Spellings that were the label before the posts were corrected to Ukrainian
 * («Паяльщик» → «Паяльник»). Nothing renders them any more, but the label
 * fallback below is exactly what a legacy free-text `specialization` relies
 * on — drop these and such a worker's post silently becomes unknown.
 */
const RETIRED_LABELS: Record<string, string> = {
    паяльщик: 'solderer',
    'старший паяльщик': 'senior_solderer',
    'ст. паяльщик': 'senior_solderer',
};

/**
 * Map whatever the DB holds — a role key, a Ukrainian label, mixed case —
 * back to the canonical role key. Unrecognized input passes through so it
 * is at least displayed rather than lost.
 */
export const normalizeRoleKey = (dbVal: string | null | undefined) => {
    if (!dbVal) return '';
    const safeVal = dbVal.trim().toLowerCase();
    const foundByValue = SPECIALIZATIONS.find((s) => s.value.toLowerCase() === safeVal);
    if (foundByValue) return foundByValue.value;
    const foundByLabel = SPECIALIZATIONS.find((s) => s.label.toLowerCase() === safeVal);
    if (foundByLabel) return foundByLabel.value;
    return RETIRED_LABELS[safeVal] ?? dbVal;
};

/** Full Ukrainian label for a role key (or label) as stored in the DB. */
export const getRoleLabel = (val: string | null | undefined) => {
    if (!val) return 'Без посади';
    const spec = SPECIALIZATIONS.find((s) => s.value === normalizeRoleKey(val));
    return spec ? spec.label : val;
};

/**
 * Compact label for a foreman-screen row. No or unknown specialization
 * reads as "Різноробочий" — the safe default on a shop floor.
 */
export const getWorkerSpec = (w: { specialization?: string | null } | null | undefined): string => {
    if (!w?.specialization) return 'Різноробочий';
    return ROLE_TRANSLATIONS[w.specialization] || 'Різноробочий';
};

/**
 * SYSTEM roles — access rights, not trades. Mirrors the backend's ROLE_RANK
 * (services/admin_service.py): below the top tier a manager may assign only
 * roles ranked strictly BELOW their own, and only to people ranked below them.
 * `director` and `super_admin` share rank 6 — they are level with each other by
 * owner decision. Keep the two ladders identical or the dossier will offer
 * roles the server refuses.
 */
const TOP_TIER = 6;

export const SYSTEM_ROLE_RANK: Record<string, number> = {
    worker: 0,
    senior: 1,
    hr: 2,
    sub_admin: 3,
    shift_supervisor: 4,
    director: TOP_TIER,
    super_admin: TOP_TIER,
};

/**
 * From here up, an actor manages peers as well as subordinates and may hand
 * out any role up to their own — mirrors FULL_AUTHORITY_RANK on the backend.
 */
export const FULL_AUTHORITY_RANK = TOP_TIER;

/** May a viewer of this rank edit or delete someone of that rank? */
export const canManageRank = (viewer: number, target: number): boolean =>
    viewer >= FULL_AUTHORITY_RANK ? viewer >= target : viewer > target;

/** May a viewer of this rank hand out a role of that rank? */
export const canAssignRank = (viewer: number, role: number): boolean =>
    viewer >= FULL_AUTHORITY_RANK ? role <= viewer : role < viewer;

/** Ukrainian labels for SYSTEM roles (access), distinct from trade labels. */
export const SYSTEM_ROLE_LABELS: Record<string, string> = {
    worker: 'Працівник',
    senior: 'Старший (вхід без QR)',
    hr: 'HR-Менеджер',
    sub_admin: 'Бригадир',
    shift_supervisor: 'Керівник зміни',
    director: 'Директор',
    super_admin: 'Керівник',
};

/**
 * What an admin may assign from the staff card — management roles are
 * granted elsewhere, never from this dropdown. The order is the dropdown
 * order admins are used to; the labels are derived so they can never drift
 * from SPECIALIZATIONS again.
 */
export const ASSIGNABLE_SPECIALIZATIONS = [
    { value: '', label: '-- Без спеціальності --' },
    ...[
        'handyman',
        'solderer',
        'welder',
        'packer',
        'preparator',
        'feeder',
        'assembler',
        'student',
        'trainee',
    ].map((value) => ({ value, label: getRoleLabel(value) })),
];
