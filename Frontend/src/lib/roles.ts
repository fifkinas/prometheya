/**
 * The single source of truth for worker roles (audit A-34).
 *
 * Four screens used to carry private copies of these dictionaries, and the
 * copies had drifted: two sort-priority maps disagreed on which roles exist,
 * and `assembler` was spelled three different ways in Ukrainian. Role keys,
 * their labels and their roster sort order live only here now; screens keep
 * purely visual concerns (colors, filter chips) local, never the wording.
 */

/**
 * Sort rank for rosters: management first, then senior trades, trades,
 * support, trainees. Call sites treat a missing role as rank 99 (last).
 */
export const ROLE_PRIORITY: Record<string, number> = {
    director: 1,
    super_admin: 2,
    hr: 3,
    shift_supervisor: 4,
    sub_admin: 5,
    group_leader: 6,
    industrial_engineer: 7,
    product_engineer: 8,
    senior_solderer: 9,
    senior_welder: 10,
    solderer: 11,
    welder: 12,
    assembler: 13,
    preparator: 14,
    feeder: 15,
    packer: 16,
    handyman: 17,
    trainee: 18,
    // Dictionary posts created in Ukrainian carry the name itself as the key
    // (owner decision D-5) — the seeded trainee trades rank with «Стажер».
    'Стажер паяльщик': 18,
    'Стажер зварник': 18,
    student: 19,
};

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
    { value: 'senior_solderer', label: 'Старший паяльщик' },
    { value: 'senior_welder', label: 'Старший зварник' },
    { value: 'solderer', label: 'Паяльщик' },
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
    solderer: 'Паяльщик',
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
    senior_solderer: 'Ст. паяльщик',
    senior_welder: 'Ст. зварник',
    group_leader: 'Груп лідер',
    shift_supervisor: 'Керівник зміни',
    director: 'Директор',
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
    return foundByLabel ? foundByLabel.value : dbVal;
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
 * (services/admin_service.py): a manager may assign only roles ranked
 * strictly BELOW their own, and only to people ranked below them. Keep the
 * two ladders identical or the dossier will offer roles the server refuses.
 */
export const SYSTEM_ROLE_RANK: Record<string, number> = {
    worker: 0,
    hr: 1,
    sub_admin: 2,
    shift_supervisor: 3,
    director: 4,
    super_admin: 5,
};

/** Ukrainian labels for SYSTEM roles (access), distinct from trade labels. */
export const SYSTEM_ROLE_LABELS: Record<string, string> = {
    worker: 'Працівник',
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
