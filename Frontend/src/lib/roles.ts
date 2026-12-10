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
    // Posts, and since «Ж-1b» (05.09.2026) dictionary rows as well: the
    // migration inserted «Директор» and «Керівник зміни» with these literal
    // codes, because slugify_post_code would have produced `dyrektor` and
    // `kerivnyk_zminy` and left the stored strings on the two people's cards
    // orphaned. They stay in this static map all the same — it is what names a
    // post on a screen whose viewer may not read «Довідник посад», and without
    // them getRoleLabel prints raw English under a name on every roster.
    { value: 'director', label: 'Директор' },
    // The bundle «Керівник» was renamed «Директор» in «Ж-1b», and this row is the
    // same job written as a post string on a handful of older cards, so it
    // reads the same word. Two rows share the label deliberately;
    // normalizeRoleKey resolves «Директор» to the `director` row above, which
    // is the one «Довідник посад» actually holds.
    { value: 'super_admin', label: 'Директор' },
    { value: 'shift_supervisor', label: 'Керівник зміни' },
    { value: 'sub_admin', label: 'Бригадир' },
    { value: 'group_leader', label: 'Груп лідер' },
    // The post, seeded by «c7e3a1d9b620» (14.09.2026); the row below it is the
    // rights bundle of the same name. The capital «М» on one and not the other
    // is what tells them apart on a screen that can show either.
    { value: 'hr_manager', label: 'HR-менеджер' },
    { value: 'hr', label: 'HR-Менеджер' },
    // «БХ-1» (13.11.2026): the two new posts of «Інше». «Бухгалтер» is a post
    // and a builtin bundle under one code, read the same on either screen.
    { value: 'accountant', label: 'Бухгалтер' },
    { value: 'order_clerk', label: 'Менеджер замовлень заводу' },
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
    hr_manager: 'HR-менеджер',
    accountant: 'Бухгалтер',
    order_clerk: 'Менеджер замовлень заводу',
    programmer: 'Програміст',
    shift_supervisor: 'Керівник зміни',
    director: 'Директор',
};

/**
 * Spellings no label above carries that still name a post. Until 10.12.2026
 * the post was written «Паяльник»; since P-192 it is «Паяльщик», the form the
 * national classifier of professions «ДК 003:2010» uses (code 7212), so the old
 * word is retired here and an old «Паяльник» renders «Паяльщик». Nothing
 * writes the old spellings any more, but the label fallback below is exactly
 * what a legacy free-text `specialization` relies on — drop these and such a
 * worker's post silently becomes unknown. «Ст. паяльщик» is the compact
 * label of `ROLE_TRANSLATIONS`, which this lookup does not read otherwise.
 */
const RETIRED_LABELS: Record<string, string> = {
    паяльник: 'solderer',
    'старший паяльник': 'senior_solderer',
    'ст. паяльник': 'senior_solderer',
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
 *
 * Since «Л-2a» (07.10.2026) the lists are the fallback, not the answer: the
 * roster ships each person's `trade_group` — the group on the post's
 * dictionary card — and `tradeGroupOf` reads it first. The lists still answer
 * for what the server has no group for (assemblers, the legacy Ukrainian
 * trainee labels) and for an older server.
 */
export interface TradeGroup {
    key: 'SOLDERERS' | 'WELDERS' | 'ASSEMBLERS';
    /** «Паяльщики» — the people, for a list grouped by who is in it. */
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
        peopleLabel: 'Паяльщики',
        processLabel: 'Паяння',
        // `connector_solderer` was missing here until «Л-1» (12.09.2026),
        // while the server has counted it as soldering all along (its card
        // stands in the solderers' group): a senior solderer marks connector
        // solderers and prints their labels, so the two sides of the same
        // question disagreed about who is a solderer. The post was split off
        // in batch 4 for the pay tier, not because the work changed.
        specs: ['senior_solderer', 'solderer', 'connector_solderer', 'Стажер паяльщик'],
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

/**
 * The server's trade groups (`core.post_groups.TRADE_GROUPS`) and the heading
 * each one reads under here. «Різноробочі» and «Фідери» are trades on the
 * server with no task button, so a post in them belongs to no heading — and
 * the server saying so outranks a post list that remembers it otherwise.
 */
const HEADING_OF_TRADE = new Map<string, TradeGroup['key'] | null>([
    ['solderer', 'SOLDERERS'],
    ['welder', 'WELDERS'],
    ['handyman', null],
    ['feeder', null],
]);

/**
 * Which trade a post belongs to, or null for one that belongs to none.
 *
 * `trade` is the roster row's `trade_group` («Л-2a»): when the server names a
 * trade it decides, so a post a director made in the welders' group is a
 * welder here the same minute. Without one — an assembler, a legacy label, an
 * older server — the post lists above answer.
 */
export const tradeGroupOf = (
    spec: string | null | undefined,
    trade?: string | null,
): TradeGroup | null => {
    if (trade && HEADING_OF_TRADE.has(trade)) {
        const heading = HEADING_OF_TRADE.get(trade);
        return TRADE_GROUPS.find((group) => group.key === heading) ?? null;
    }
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
 * top tier the comparison flips to «not higher than mine», so one «Директор»
 * can still correct another.
 *
 * Seven bundles, and since «Ж-1b» (05.09.2026) the list IS the plant's org chart.
 * «Керівник» became «Директор» — the word on screen only; the code, the rank
 * and the break-glass protection are untouched — and «Керівник зміни» came back
 * as a bundle of its own on the step that was written for it. Its code is
 * `shift_lead`, NOT `shift_supervisor`: that one is the POST the two of them
 * carry, and a post code and a bundle code stay two different namespaces.
 *
 * «HR-Менеджер» moved 2 → 4 on 27.08.2026 so that a foreman's card — rank 3 —
 * is hers to edit. Rank 5 is SUPERVISOR_RANK on the backend: whoever stands
 * there may edit any brigade's closed shift and recall another foreman's,
 * which is «Керівник зміни»'s whole day and why the step stood empty until it
 * had a holder.
 */
const TOP_TIER = 6;

export const SYSTEM_ROLE_RANK: Record<string, number> = {
    worker: 0,
    senior: 1,
    sub_admin: 3,
    hr: 4,
    // «БХ-1»: HR's sibling, the payroll's reader.
    accountant: 4,
    shift_lead: 5,
    super_admin: TOP_TIER,
    programmer: TOP_TIER,
};

/**
 * The rank to judge somebody by: the server's answer, or this table.
 *
 * The table holds the seven builtin codes and nothing else, and most of the
 * plant wears a post bundle («post_12» and the like) that is not among them —
 * so every gate that read it straight saw rank 0 and offered a foreman's card
 * to somebody the server then refused. Since «Л-2d» (fix 8) the rank rides on
 * the row it belongs to: `role_rank` on a staff row, `rank` in check-session.
 *
 * The table stays as the fallback, for a phone still running yesterday's
 * bundle against today's server: an old client keeps exactly the behaviour it
 * had, and nothing here can read as «rank unknown, therefore rank 0» for a
 * server that did answer.
 */
export const rankOf = (
    serverRank: number | null | undefined,
    roleCode: string | null | undefined,
): number => serverRank ?? SYSTEM_ROLE_RANK[roleCode ?? ''] ?? 0;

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
 * «Директор» opens at 20 and 10 stays free, which is what a column spaced in
 * tens is FOR: «Керівник зміни» was slotted in at 35 — under «Програміст» (30)
 * and over «Бригадир» (40), where rank 5 belongs — without renumbering anybody.
 * 10 would have listed the shift lead above the director.
 */
export const SYSTEM_ROLE_ORDER: Record<string, number> = {
    super_admin: 20,
    programmer: 30,
    shift_lead: 35,
    sub_admin: 40,
    hr: 50,
    accountant: 55,
    senior: 60,
    worker: 70,
};

/** A role nobody ordered sorts to the bottom, never above «Директор». */
export const UNORDERED_ROLE = 999;

/**
 * Post codes that may never enter «Довідник посад» — mirrors
 * MANAGEMENT_SPECIALIZATIONS in services/admin_service.py.
 *
 * What is left is the three codes that are also BUNDLE codes. A dictionary post
 * spelled `super_admin` would be a second, unguarded way of becoming
 * management: the post hands out a bundle of its own, and two things under one
 * name are read as one thing sooner or later.
 *
 * 'director' and 'shift_supervisor' left this list in «Ж-1b» (05.09.2026). They
 * are ordinary dictionary rows now — «Директор» and «Керівник зміни», inserted
 * by the migration with their literal codes — and leaving them here would grey
 * out, on this screen alone, two posts the server hands out without complaint.
 *
 * The frontend needs the list only to say WHY such a post cannot be picked. It
 * used to render as «Директор (не активна)», which reads like a broken row
 * rather than like "this person is management".
 */
export const MANAGEMENT_SPECIALIZATIONS = ['sub_admin', 'super_admin', 'hr'];

/**
 * From here up, an actor manages peers as well as subordinates and may hand
 * out any role up to their own — mirrors FULL_AUTHORITY_RANK on the backend.
 */
export const FULL_AUTHORITY_RANK = TOP_TIER;

/**
 * «Керівник зміни» and up — mirrors SUPERVISOR_RANK on the backend. Since
 * «Х-2» (07.10.2026) the doors that used to open at rank 6 open here, always
 * over somebody strictly below: the password reset, the kiosk reset, view-as,
 * the stealth switches.
 */
export const SUPERVISOR_RANK = 5;

/** May a viewer of this rank edit or delete someone of that rank? */
export const canManageRank = (viewer: number, target: number): boolean =>
    viewer >= FULL_AUTHORITY_RANK ? viewer >= target : viewer > target;

/** May a viewer of this rank hand out a role of that rank? */
export const canAssignRank = (viewer: number, role: number): boolean =>
    viewer >= FULL_AUTHORITY_RANK ? role <= viewer : role < viewer;

/**
 * May a viewer of this rank REGISTER somebody straight onto a role of that
 * rank? Strictly below, and the top tier is not excused — mirrors
 * `assert_registrable_bundle` in services/admin_posts.py.
 *
 * The rule above bends at the top so that one director can correct another;
 * this one does not bend at all, because there is nobody to correct yet. A card
 * is created below its creator and promoted afterwards by a hand that holds
 * the authority, which is also the only path that leaves a trace in the role
 * journal. Since «Ж-1b» this is what makes «Директор» unpickable on the
 * registration form for every reader in the plant, the director included.
 */
export const canRegisterRank = (viewer: number, role: number): boolean => role < viewer;

/**
 * Ukrainian labels for SYSTEM roles (access), distinct from trade labels.
 *
 * Only the seven that ship. A person still holding a retired code would read as
 * that raw code here — which cannot happen, because e5b2c8a41f36 moved every
 * holder before deleting the rows, and `workers.system_role` is a foreign key
 * into `roles` that would refuse the value now.
 */
export const SYSTEM_ROLE_LABELS: Record<string, string> = {
    worker: 'Працівник',
    senior: 'Старший (вхід без QR)',
    hr: 'HR-Менеджер',
    accountant: 'Бухгалтер',
    sub_admin: 'Бригадир',
    shift_lead: 'Керівник зміни',
    super_admin: 'Директор',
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
 * The same caption where the post is NOT already on screen beside it.
 *
 * `systemRoleLabel` answers a post bundle with nothing, which is right under a
 * name in a roster — the post is the line above. It is wrong in a header or on
 * a card that shows the bundle alone: there the empty string reads as a broken
 * build, and since «Л-2c» moves the plant's foreman onto her post's own bundle
 * it would be the first thing she sees («Л-2d», fix 8). Given the post's own
 * name, the bundle is called by it — because that is exactly what it is.
 *
 * The fallback is deliberately not the raw `post_12`: a screen with no post
 * name to hand says «Набір посади» rather than an internal code.
 */
export const bundleLabel = (
    role: string | null | undefined,
    postLabel: string | null | undefined,
): string => (isPostBundle(role) ? postLabel?.trim() || 'Набір посади' : systemRoleLabel(role));

/**
 * Which kind of thing a rights row is, for the `Badge` beside its name.
 *
 * «Директор» and «Старший» exist twice over — as a POST in «Довідник посад» and
 * as a BUNDLE in «Системні ролі» — and the two are edited on different screens
 * by different rights. A list that shows both without saying which is which is
 * the «rights read differently on different screens» complaint in miniature.
 */
export const BUNDLE_KIND_LABEL = { post: 'посада', bundle: 'набір прав' } as const;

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
