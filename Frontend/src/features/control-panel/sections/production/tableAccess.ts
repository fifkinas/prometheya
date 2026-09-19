import type { PostOption, WorkplaceWithBinding } from '@/api/production.api';

/**
 * The words «Хто працює за столом» is said in, on both screens that say it.
 *
 * The control lives twice — in the panel's table and on the foreman's phone,
 * because the person who narrows a table is walking the floor while the shift
 * runs — and two copies of these sentences would drift the first time one of
 * them was reworded. The dialog itself is shared for the same reason.
 */

/**
 * The restriction in the words the dictionary uses, for the row and the confirm.
 *
 * A code the dictionary no longer offers still displays as its own code: the
 * table really does refuse everyone but that post until a person changes it,
 * and printing nothing would make a closed table look open.
 */
export const accessLabels = (codes: string[] | null, options: PostOption[]): string[] =>
    (codes ?? []).map((code) => options.find((post) => post.code === code)?.label_uk ?? code);

/** What the row shows when nothing is written: the normal state of a table. */
export const ANYONE = 'Будь-хто';

/** Said after the write, naming the table so a wrong row is visible at once. */
export const accessSaved = (label: string, named: string[]): string =>
    named.length === 0
        ? `Стіл «${label}» відкрито для всіх посад.`
        : `За столом «${label}» працюють: ${named.join(', ')}.`;

/**
 * Whether this save shuts out the person standing at the table right now.
 *
 * The only case worth a question: narrowing is reversible and takes one tap to
 * undo, but nobody looking at the panel — or at their own phone in another
 * aisle — can see who is at that bench. A post the dictionary no longer offers
 * is compared by its own code, which is what `accessLabels` leaves.
 */
export const shutsOutOccupant = (workplace: WorkplaceWithBinding, named: string[]): boolean =>
    named.length > 0 &&
    workplace.binding !== null &&
    (workplace.binding.post_label === null || !named.includes(workplace.binding.post_label));

/**
 * The question asked before shutting somebody out.
 *
 * Their own binding holds until the shift ends — the gate sits after the
 * idempotent return — so what they lose is the NEXT one, and the sentence says
 * exactly that rather than implying they are being sent away now.
 */
export const shutsOutQuestion = (
    workplace: WorkplaceWithBinding,
    named: string[],
): { title: string; message: string; confirmLabel: string } => {
    const occupant = workplace.binding;
    const who = occupant
        ? `${occupant.full_name}${occupant.post_label ? ` (${occupant.post_label})` : ', посада не вказана'}`
        : '';
    return {
        title: `Звузити доступ до столу «${workplace.label_uk}»?`,
        message: `За столом зараз ${who}, і в новому списку цієї посади немає: ${named.join(', ')}. Нинішнє закріплення залишиться до кінця зміни, а наступного разу стіл його не пустить.`,
        confirmLabel: 'Звузити доступ',
    };
};
