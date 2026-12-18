import type { BadgeTone, SelectOption } from '@/components/ui';
import { formatFullDate } from '@/lib/date';
import { plural } from '@/lib/plural';

/**
 * How the office carries somebody on paper.
 *
 * Not what they do on the floor: «Стажер паяльщик» is a row in «Довідник посад»
 * (`specializations.is_trainee`) and decides the work and the promotion, while
 * this decides how the office files the person meanwhile. The two axes are
 * independent and routinely disagree — `docs/database.md` §«The two office
 * columns» has why nothing joins them.
 *
 * The column rides on EXPORT_SALARY, so a foreman's roster carries no such key
 * at all. `undefined` is «not yours to see» and `null` is «nobody has said yet»
 * — two different facts that must not collapse into one truthiness check.
 */
export type EmploymentKind = 'official' | 'unofficial' | 'trainee';

export const EMPLOYMENT_LABELS: Record<EmploymentKind, string> = {
    official: 'Офіційно',
    unofficial: 'Неофіційно',
    trainee: 'Стажер',
};

/**
 * «Ж-11» (P-233 D1): the date beside «Оформлення» is named by the kind it
 * dates. «Діє з» said nothing about what starts, so the official date the
 * office asked for was there and nobody read it as such. One map, so the card
 * and the registration form cannot name it two ways.
 */
export const EMPLOYMENT_SINCE_LABELS: Record<EmploymentKind, string> = {
    official: 'Офіційно з',
    unofficial: 'Неофіційно з',
    trainee: 'Стажується з',
};

/**
 * The hint under that date, on the card and on the registration form, by the
 * kind it dates. One hint for all three said «Дата з наказу чи договору» under
 * «Неофіційно з», and an unofficial person read the field as the day of an
 * official hire that has no order and no contract (owner, 18.12.2026).
 */
export const EMPLOYMENT_SINCE_HINTS: Record<EmploymentKind, string> = {
    official: 'Дата з наказу чи договору. Не пізніше сьогодні',
    unofficial: 'Перший день неофіційної роботи. Не пізніше сьогодні',
    trainee: 'Перший день стажування. Не пізніше сьогодні',
};

/**
 * «Ж-11b» (P-239 D3): the line under a date of «Оформлення» for a session
 * with a floor: the earliest day the server takes from it (`earliest`, ISO,
 * named by the server, never the device's clock). Further back is the
 * director's or the programmer's, and the line says so before the round trip.
 */
export function employmentFloorLine(earliest: string): string {
    return `Не раніше ніж ${formatFullDate(earliest)}. Давнішу дату ставить директор або програміст.`;
}

/**
 * A date field's hint with the floor's line after it; the hint alone where
 * the session has no floor (null at full authority, absent from an older server).
 */
export function withFloorLine(hint: string, earliest: string | null | undefined): string {
    if (!earliest) return hint;
    return `${hint.replace(/\.$/, '')}. ${employmentFloorLine(earliest)}`;
}

/**
 * The registration form's refusal of a later day, word for word the server's
 * (`admin_people.KIND_SINCE_AHEAD`): the cause, then the two ways out.
 */
export const EMPLOYMENT_SINCE_AHEAD =
    'Дата оформлення не може бути пізніше за сьогодні. Вкажіть дату з наказу чи договору, а майбутній перший день - у полі «Дата виходу».';

/**
 * The employment wash behind a person's card — «офіційно» green,
 * «неофіційно» red, «стажер» amber.
 *
 * Deliberately weaker than anything else on the card — /8 against the card's
 * surface reads as a shade of the card, not as a status. It is background
 * information about the person, and it must never compete with the badge that
 * says whether they are here today. Shared by the HR calendar and the «Огляд»
 * roster so the same person is washed the same colour on both screens
 * (owner, 28.08.2026: «в огляді таке саме, як в ейчар-панелі»).
 *
 * Render it as its own absolutely-positioned `-z-10` layer inside a
 * `relative isolate overflow-hidden` card, never as a second `bg-*` class on
 * the card itself: the card already sets a background utility, and two
 * utilities for one property leave the winner to stylesheet order.
 */
export const EMPLOYMENT_TINT: Record<EmploymentKind, string> = {
    official: 'bg-success/8',
    unofficial: 'bg-danger/8',
    // Amber for the same reason it is amber everywhere else in this product:
    // a state that is neither settled nor wrong, and is expected to end.
    trainee: 'bg-warning/8',
};

/**
 * The same three colours as a Badge, for the screens that are ABOUT people
 * rather than about today.
 *
 * The attendance screens wash the card instead (`EMPLOYMENT_TINT`): sixty
 * badges there would bury the one thing those screens exist to answer, which
 * is who is here. «Люди» answers «хто ця людина», and there the filing is one
 * of the few facts a row has room to state outright.
 */
export const EMPLOYMENT_TONE: Record<EmploymentKind, BadgeTone> = {
    official: 'success',
    unofficial: 'danger',
    trainee: 'warning',
};

/**
 * The three choices for a «Оформлення» Select, in the order HR reads them.
 *
 * No empty option: every Select that offers these pairs them with
 * `placeholder="Не вказано"`, which the primitive renders as a disabled row.
 * Clearing an answer back to «не вказано» is a thing the API allows and no
 * screen offers — mis-picking a dropdown must not erase what the office filed.
 */
export const EMPLOYMENT_OPTIONS: SelectOption[] = [
    { value: 'official', label: EMPLOYMENT_LABELS.official },
    { value: 'unofficial', label: EMPLOYMENT_LABELS.unofficial },
    { value: 'trainee', label: EMPLOYMENT_LABELS.trainee },
];

/**
 * The label for a value known only to be a string — the archived card reads a
 * looser payload than the roster does.
 *
 * An unrecognised value is printed as it came rather than dropped: it is what
 * the database holds, and blanking it would tell the reader the field is empty
 * when it is not.
 */
export function employmentLabel(kind: string): string {
    return kind in EMPLOYMENT_LABELS ? EMPLOYMENT_LABELS[kind as EmploymentKind] : kind;
}

/**
 * Whether `code` names a post «Довідник посад» flags as a trainee post.
 *
 * Only an explicit `true` counts: a dictionary payload that does not carry the
 * flag must mean «no suggestion», never a wrong one.
 */
export function isTraineePost(
    posts: readonly { value: string; is_trainee?: boolean | undefined }[] | undefined,
    code: string,
): boolean {
    return posts?.some((post) => post.value === code && post.is_trainee === true) ?? false;
}

/** «Оформлення» after a post was picked, and whether the form put it there. */
export interface EmploymentAfterPost {
    kind: EmploymentKind | null;
    /** True while the value is the form's own suggestion, not a person's answer. */
    suggested: boolean;
}

/**
 * What picking a post does to «Оформлення»: a suggestion, never a rule.
 *
 * The owner, 11.09.2026: a trainee post should put «Стажер» in the field. The
 * two columns stay independent all the same (`docs/database.md` §«The two
 * office columns»), so the form only fills a field nobody has answered, and a
 * filled one is never overwritten — «Стажер паяльщик» filed as «Офіційно» is a
 * real, allowed case. Shared by the registration form, the worker card and the
 * dossier so the three cannot hold three versions of the rule.
 *
 * A suggestion the form made is withdrawn when the post that justified it is
 * swapped for an ordinary one: left behind, it would be an answer nobody gave,
 * and the registration form's «Оберіть оформлення» check would pass on it.
 */
export function employmentAfterPost(
    postIsTrainee: boolean,
    current: EmploymentKind | null,
    suggested: boolean,
): EmploymentAfterPost {
    if (postIsTrainee && current === null) return { kind: 'trainee', suggested: true };
    if (!postIsTrainee && suggested) return { kind: null, suggested: false };
    return { kind: current, suggested };
}

/**
 * The line under «Оформлення» when the post is a trainee one, or null.
 *
 * Said in the field's own hint rather than in a toast: it describes the form
 * as it stands, and it has to stay readable for as long as the two disagree.
 */
export function traineePostHint(
    postIsTrainee: boolean,
    current: EmploymentKind | null,
    suggested: boolean,
): string | null {
    if (!postIsTrainee || current === null) return null;
    if (current === 'trainee') {
        return suggested
            ? 'Посада стажерська - оформлення підставлено як «Стажер». Змініть, якщо на папері інакше.'
            : null;
    }
    return `Посада стажерська, а оформлення - «${EMPLOYMENT_LABELS[current]}». Це дозволено.`;
}

/**
 * «Ж-9»: the four lists a «Явка» can be cut by — the three kinds and the
 * people with none («не вказано», which also takes a deleted person's row), so
 * the four always add up to the plain file. The server's `employment` values.
 */
export type EmploymentFilter = EmploymentKind | 'none';

/** The card's order: the toggles are drawn, and the files named, in it. */
export const EMPLOYMENT_FILTERS: readonly EmploymentFilter[] = [
    'official',
    'unofficial',
    'trainee',
    'none',
];

/** A toggle names a list of people, so the label is plural. */
export const EMPLOYMENT_FILTER_LABELS: Record<EmploymentFilter, string> = {
    official: 'Офіційні',
    unofficial: 'Неофіційні',
    trainee: 'Стажери',
    none: 'Не вказано',
};

const EMPLOYMENT_FILE_WORDS: Record<EmploymentFilter, string> = {
    official: 'офіційні',
    unofficial: 'неофіційні',
    trainee: 'стажери',
    none: 'без_оформлення',
};

/** The ticked lists in the card's order, whatever order they were ticked in. */
export function orderedFilters(chosen: readonly EmploymentFilter[]): EmploymentFilter[] {
    return EMPLOYMENT_FILTERS.filter((kind) => chosen.includes(kind));
}

/**
 * The file name's tail the server writes — «офіційні_стажери»; all four is
 * «за_оформленням». The browser falls back on it only when the header is lost.
 */
export function employmentFilePart(chosen: readonly EmploymentFilter[]): string {
    const kinds = orderedFilters(chosen);
    if (kinds.length === EMPLOYMENT_FILTERS.length) return 'за_оформленням';
    return kinds.map((kind) => EMPLOYMENT_FILE_WORDS[kind]).join('_');
}

/**
 * The period button names the file it gives — the ticked lists joined by a
 * plus; with nothing ticked it is the plain «Явка і виробіток за період».
 */
export function periodButtonLabel(chosen: readonly EmploymentFilter[]): string {
    const kinds = orderedFilters(chosen);
    if (kinds.length === 0) return 'Явка і виробіток за період';
    if (kinds.length === EMPLOYMENT_FILTERS.length) return 'Явка за період: за оформленням';
    return `Явка за період: ${kinds
        .map((kind) => EMPLOYMENT_FILTER_LABELS[kind].toLowerCase())
        .join(' + ')}`;
}

/** Said under the toggles once one is ticked — what the file holds and why. */
export const EMPLOYMENT_FILTER_HINT =
    'У файлі лише ті, хто того дня мав одне з обраних оформлень; хто змінив його пізніше - позначено у «Примітці».';

/** The run before the current «Оформлення» (P-154 B3); `since` null before the records. */
export interface EmploymentPrevious {
    kind: EmploymentKind | null;
    since: string | null;
}

function kindWord(kind: EmploymentKind | null, first: boolean): string {
    if (kind) return EMPLOYMENT_LABELS[kind];
    return first ? 'Не вказано' : 'не вказано';
}

/**
 * The quiet line under «Оформлення» and «Діє з»: what the base holds, as saved.
 *
 * «Офіційно з 07.10.2026 · до того Неофіційно з 17.09.2026»; a first run has no
 * «до того», and a previous run with no date reads «до того Неофіційно». Null
 * when there is nothing to say — no kind and nothing before it.
 */
export function employmentHistoryLine(
    kind: EmploymentKind | null,
    since: string | null,
    previous: EmploymentPrevious | null,
): string | null {
    if (!kind && !previous) return null;
    const now = kindWord(kind, true) + (kind && since ? ` з ${formatFullDate(since)}` : '');
    if (!previous) return now;
    const before =
        kindWord(previous.kind, false) +
        (previous.since ? ` з ${formatFullDate(previous.since)}` : '');
    return `${now} · до того ${before}`;
}

/**
 * The hint under «Діє з» while a typed date differs from the saved one:
 * «Було з 06.11.2026 — стане з 07.10.2026: на 30 днів раніше». A state under the
 * field, not a dialog — the act is reversible (P-154 B3). Null when the two
 * agree or either is missing.
 */
export function sinceShiftHint(saved: string | null, typed: string | null): string | null {
    if (!saved || !typed || saved === typed) return null;
    const days = Math.round((Date.parse(typed) - Date.parse(saved)) / 86_400_000);
    if (!Number.isFinite(days) || days === 0) return null;
    const count = Math.abs(days);
    return (
        `Було з ${formatFullDate(saved)} - стане з ${formatFullDate(typed)}: ` +
        `на ${count} ${plural(count, 'день', 'дні', 'днів')} ${days < 0 ? 'раніше' : 'пізніше'}`
    );
}

/** The toast after «Скасувати останню зміну»: what the card holds again, and since when. */
export function undoneLine(kind: EmploymentKind | null, since: string | null): string {
    return (
        `Зміну скасовано: знову «${kindWord(kind, true)}»` +
        (kind && since ? ` з ${formatFullDate(since)}` : '')
    );
}
