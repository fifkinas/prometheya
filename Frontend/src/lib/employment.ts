import type { BadgeTone, SelectOption } from '@/components/ui';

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
