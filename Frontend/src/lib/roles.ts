/**
 * The single source of truth for worker roles (audit A-34).
 *
 * Four screens used to carry private copies of these dictionaries, and the
 * copies had drifted: two sort-priority maps disagreed on which roles exist,
 * and `assembler` was spelled three different ways in Ukrainian. Role keys,
 * their labels and their roster sort order live only here now; screens keep
 * purely visual concerns (colors, filter chips) local, never the wording.
 */

import type { TaskType } from '@/types';

// The ROLE_PRIORITY sort map that lived here is retired: roster order now
// ships from the backend as `spec_order` on each worker (the director's
// drag-order of «Довідник посад», services/spec_order.py). A frontend copy
// could only drift from the reports; `compareWorkers` below is how call sites
// consume it, and it is the ONLY way any list of people may be ordered.

/**
 * A person the backend sent no `spec_order` for sorts last, never first.
 *
 * Larger than any rank the backend can produce: dictionary ranks are
 * DICT_ORDER_BASE + display_order, and display_order defaults to 9999, so
 * 10099 is reachable. The three call sites that each wrote `?? 9999` were
 * therefore ordering an unranked person ABOVE a post at the end of the
 * dictionary — quietly, and differently on each screen.
 */
export const UNORDERED_SPEC = Number.MAX_SAFE_INTEGER;

/** The shape any screen's row must expose to be sorted. */
export interface SortableWorker {
    // `| undefined` spelled out because the project runs with
    // exactOptionalPropertyTypes: without it a caller whose field is
    // `number | undefined` cannot pass its rows in at all.
    spec_order?: number | null | undefined;
    full_name?: string | null | undefined;
    id: number;
}

/**
 * **The canonical order of people, everywhere: «посада → прізвище → id».**
 *
 * The owner, 22.08.2026: «ЛЮДИ НЕ ДОЛЖНЫ ПЕРЕМЕЩАТЬСЯ В СПИСКЕ».
 *
 * That is not a preference about aesthetics, it is a constraint on what may
 * enter a sort key: **nothing that changes during the day.** Three screens
 * used to sort by attendance first, so marking somebody present tore their row
 * out of the list and dropped it somewhere else, while the foreman's finger
 * was still moving toward the next name.
 *
 * Conflicts, unmarked people and preliminary marks did not stop mattering —
 * they stopped being an ORDER and became a MARK: a border, a badge, a counter
 * on the tab. Attention is drawn by colour; a person is found by name.
 *
 * `id` is the final tiebreak so two people sharing a post AND a name (which
 * happens — ix_workers_full_name_lower is deliberately not unique) still have
 * one fixed order rather than whatever the last refetch happened to produce.
 *
 * The 'uk' locale is load-bearing: without it «і», «ї» and «є» compare by
 * UTF-16 code unit and «Іваненко» sorts after «Яременко».
 */
export const compareWorkers = (a: SortableWorker, b: SortableWorker): number =>
    (a.spec_order ?? UNORDERED_SPEC) - (b.spec_order ?? UNORDERED_SPEC) ||
    (a.full_name || '').localeCompare(b.full_name || '', 'uk') ||
    a.id - b.id;

/** Every role the system knows, with its full Ukrainian label. */
export const SPECIALIZATIONS = [
    { value: '', label: 'Без посади' },
    // First in every list by owner instruction (22.08.2026) — the rank is
    // pinned in services/spec_order.py, not taken from the drag-order.
    { value: 'programmer', label: 'Програміст' },
    // Posts, not bundles. 'director' and 'shift_supervisor' stopped being
    // «набори прав» in e5b2c8a41f36 and stayed here, because four people carry
    // them as job titles and getRoleLabel would otherwise print raw English
    // under their names in every roster and every sheet.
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
    programmer: 'Програміст',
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

/**
 * The three trades the plant records output for, and which posts do them.
 *
 * `TASK_TYPES` names the same three things from the other side — what was
 * done rather than who did it — and two of the pay rates on `workers` are
 * keyed to them, so this cannot simply become a dictionary the director edits.
 * What it can stop being is three private copies of one idea.
 *
 * `WorkerPicker` matched by substring, so the «Зварювання» tag swept in a
 * «Старший зварник» by accident and missed «Стажер зварник» entirely — one
 * post in because its key happens to contain another's, one out because its
 * key is Ukrainian. Membership is spelled out here instead, and read through
 * `normalizeRoleKey`, so a legacy «Паяльщик» lands in the same group as a
 * modern `solderer`.
 */
export interface TradeGroup {
    key: 'SOLDERERS' | 'WELDERS' | 'ASSEMBLERS';
    /** «Паяльники» — the people, for a list grouped by who is in it. */
    peopleLabel: string;
    /**
     * «Паяння» — the work, for a filter standing next to the task buttons.
     *
     * `TaskType`, not `string`: the paragraph above says this names the same
     * three things `TASK_TYPES` does, and while it was a bare string that was
     * only a claim in a comment. Now a fourth trade, or a reworded task type,
     * fails the build instead of quietly filling the output form with a
     * process the buttons cannot show.
     */
    processLabel: TaskType;
    specs: readonly string[];
}

export const TRADE_GROUPS: readonly TradeGroup[] = [
    {
        key: 'SOLDERERS',
        peopleLabel: 'Паяльники',
        processLabel: 'Паяння',
        specs: ['senior_solderer', 'solderer', 'Стажер паяльщик'],
    },
    {
        key: 'WELDERS',
        peopleLabel: 'Зварники',
        processLabel: 'Зварювання',
        specs: ['senior_welder', 'welder', 'Стажер зварник'],
    },
    {
        key: 'ASSEMBLERS',
        peopleLabel: 'Комплектувальники',
        processLabel: 'Збірка',
        specs: ['assembler'],
    },
];

/** Which trade a post belongs to, or null for one that belongs to none. */
export const tradeGroupOf = (spec: string | null | undefined): TradeGroup | null => {
    const key = normalizeRoleKey(spec);
    if (!key) return null;
    return TRADE_GROUPS.find((group) => group.specs.includes(key)) ?? null;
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
 * SYSTEM roles — access rights, not trades. The SHIPPED FALLBACK, not the
 * truth: since batch 10 the bundles are rows in `roles`, and every screen that
 * can reach `GET /admin/roles` reads its ranks and labels from there
 * (core/role_registry.py holds the identical fallback on the backend).
 *
 * The three maps below stay for the screens that have no such call — the login
 * gate in useWorkerAuth, and the dossier before its roles query resolves — and
 * for the rule itself: below the top tier a manager may assign only bundles
 * ranked strictly BELOW their own, and only to people ranked below them. At the
 * top tier the comparison flips to «not higher than mine», so one «Керівник»
 * can still correct another.
 *
 * Six bundles: the original seven, less the two e5b2c8a41f36 retired for
 * naming nothing («Директор» was a second name for the same rights «Керівник»
 * holds, «Керівник зміни» never had a holder), plus «Програміст».
 *
 * «HR-Менеджер» moved 2 → 4 on 27.08.2026 so that a foreman's card — rank 3 —
 * is hers to edit. Rank 5 is where SUPERVISOR_RANK sits on the backend now,
 * and it is deliberately empty: authority over people and authority over
 * shifts are different axes, and that number is where they part.
 */
const TOP_TIER = 6;

export const SYSTEM_ROLE_RANK: Record<string, number> = {
    worker: 0,
    senior: 1,
    sub_admin: 3,
    hr: 4,
    super_admin: TOP_TIER,
    programmer: TOP_TIER,
};

/**
 * Where each role sits in a list of roles, ascending — mirrors
 * ROLE_DISPLAY_ORDER in services/admin_service.py.
 *
 * Separate from SYSTEM_ROLE_RANK on purpose. Rank answers "who may edit whom"
 * and is far too coarse to sort by — two bundles may share a step, and the ones
 * that did were listed in whatever order this object's keys happened to be
 * typed in. The panel's own list already reads this from the server
 * (GET /admin/roles); this copy exists for the dossier's Select, which is
 * assembled from the rank ladder rather than fetched.
 *
 * «Керівник» opens at 20, not 10: the gap is where «Директор» used to sit, and
 * this column exists precisely so that nothing has to be renumbered.
 */
export const SYSTEM_ROLE_ORDER: Record<string, number> = {
    super_admin: 20,
    programmer: 30,
    sub_admin: 40,
    hr: 50,
    senior: 60,
    worker: 70,
};

/** A role nobody ordered sorts to the bottom, never above «Керівник». */
export const UNORDERED_ROLE = 999;

/**
 * Post codes that may never enter «Довідник посад» — mirrors
 * MANAGEMENT_SPECIALIZATIONS in services/admin_service.py.
 *
 * They are management codes that some people also carry as their stored
 * `specialization`. The backend refuses to create a dictionary entry for any of
 * them, because `specialization === 'shift_supervisor'` is read as management
 * elsewhere — so a post named like one of these would be a ladder up.
 *
 * 'director' and 'shift_supervisor' stay on the list although e5b2c8a41f36
 * deleted both BUNDLES. Four people still carry them as job titles, and a
 * dictionary post with either code would collide with a live value.
 *
 * The frontend needs the list only to say WHY such a post cannot be picked. It
 * used to render as «Директор (не активна)», which reads like a broken row
 * rather than like "this person is management".
 */
export const MANAGEMENT_SPECIALIZATIONS = [
    'sub_admin',
    'shift_supervisor',
    'director',
    'super_admin',
    'hr',
];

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

/**
 * Ukrainian labels for SYSTEM roles (access), distinct from trade labels.
 *
 * Only the six that ship. A person still holding a retired code would read as
 * that raw code here — which cannot happen, because e5b2c8a41f36 moved every
 * holder before deleting the rows, and `workers.system_role` is a foreign key
 * into `roles` that would refuse the value now.
 */
export const SYSTEM_ROLE_LABELS: Record<string, string> = {
    worker: 'Працівник',
    senior: 'Старший (вхід без QR)',
    hr: 'HR-Менеджер',
    sub_admin: 'Бригадир',
    super_admin: 'Керівник',
    programmer: 'Програміст',
};

/**
 * A bundle «Д1» created for a post rather than a person naming it.
 *
 * These are an implementation detail of «права за посадою»: the code is
 * `post_` and the dictionary row's id, they are filtered out of GET
 * /admin/roles, and nobody ever types one. A screen that has such a code in
 * hand knows the person's post already — it is the line above — so the honest
 * caption is none at all.
 */
export const isPostBundle = (role: string | null | undefined): boolean =>
    /^post_\d+$/.test(role ?? '');

/**
 * The caption under a name in the sidebar: whatever bundle the session says,
 * named in Ukrainian.
 *
 * Falls back to the raw code on purpose. Since batch 10 a bundle can be
 * invented from the control panel, and its code («kontroler_yakosti») is what
 * the session answer carries — this map only knows the seven that ship. The
 * two screens this replaced answered every unknown code with «Бригадир», so an
 * HR manager read as a foreman on their own screen. A latin code on screen is
 * ugly; a wrong job title is a lie.
 *
 * A post bundle is the one code that falls back to nothing instead: `post_11`
 * is not even ugly-but-true, it is meaningless, and the post it stands for is
 * already on screen wherever this caption is drawn.
 */
export const systemRoleLabel = (role: string | null | undefined): string =>
    isPostBundle(role) ? '' : (role && SYSTEM_ROLE_LABELS[role]) || role || '';

/**
 * Ukrainian → the latin code a «набір прав» is stored under.
 *
 * The director names the bundle «Контролер якості»; the code is what fourteen
 * string comparisons in the backend and the session answer carry, and it is
 * validated as `^[a-z][a-z0-9_]{1,39}$`. Nobody should have to type a latin
 * transliteration by hand to create a role, so the form fills it in — the field
 * stays editable, this is a suggestion and not a rule.
 */
const UK_TO_LATIN: Record<string, string> = {
    а: 'a',
    б: 'b',
    в: 'v',
    г: 'h',
    ґ: 'g',
    д: 'd',
    е: 'e',
    є: 'ie',
    ж: 'zh',
    з: 'z',
    и: 'y',
    і: 'i',
    ї: 'i',
    й: 'i',
    к: 'k',
    л: 'l',
    м: 'm',
    н: 'n',
    о: 'o',
    п: 'p',
    р: 'r',
    с: 's',
    т: 't',
    у: 'u',
    ф: 'f',
    х: 'kh',
    ц: 'ts',
    ч: 'ch',
    ш: 'sh',
    щ: 'shch',
    ь: '',
    ю: 'iu',
    я: 'ia',
    "'": '',
    '’': '',
};

export const roleCodeFromLabel = (label: string): string => {
    // replace() rather than spreading the string: the linter is right that
    // spreading splits by code point, and a stray emoji in a role name would
    // come apart. A single-character regex sweep has no such edge.
    const latin = label
        .toLowerCase()
        .replace(/./gu, (ch) => UK_TO_LATIN[ch] ?? ch)
        .replace(/[^a-z0-9]+/g, '_')
        .replace(/^_+|_+$/g, '');
    if (!latin) return '';
    // The pattern demands a letter first: «7 бригада» would otherwise produce a
    // code the server refuses with a message about latin letters.
    const safe = /^[a-z]/.test(latin) ? latin : `r_${latin}`;
    return safe.slice(0, 40);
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
