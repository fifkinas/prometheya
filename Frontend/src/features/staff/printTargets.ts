import type { PrintRole } from '@/api/staff.api';
import type { WorkerInfo } from '@/types';

/**
 * The answers that travel with the print picker, and belong to neither screen.
 *
 * «Друк» exists in two places since «Л-1» (12.09.2026) — the foreman panel's
 * tab and the worker cabinet's — and both ask the same three questions beside
 * the list of faces: which sticker series, how long a run, and what to say
 * about where the series came from. A second copy of any of them is a copy
 * that goes stale, which is the whole defect this batch was opened for.
 *
 * Its own module rather than exports beside the component: a file that exports
 * both a component and shared constants breaks fast refresh, and the linter
 * says so.
 */

/**
 * How far a session may print for other people, as `reach_of` decided it.
 *
 * «plant» is a `view_all_logs` holder, «trade» a senior over his own people,
 * «nobody» everyone else. The server answers it once, in check-session, so the
 * panel and the cabinet cannot disagree about it.
 */
export type PrintFor = 'plant' | 'trade' | 'nobody';

/** The two label series the printer accepts, under their post labels. */
export const ROLES: { value: PrintRole; label: string }[] = [
    { value: 'solderer', label: 'Паяльщик' },
    { value: 'welder', label: 'Зварник' },
];

const ROLE_LABELS: Record<PrintRole, string> = {
    solderer: 'Паяльщик',
    welder: 'Зварник',
};

/**
 * How long a run may be.
 *
 * The two screens that mount the picker are exactly the two that ask for a
 * number of labels, and a clamp that disagreed between them would put a 422
 * under one of the two buttons.
 */
export const clampAmount = (raw: string): number => {
    const digits = raw.replace(/\D/g, '');
    if (!digits) return 1;
    return Math.min(1000, Math.max(1, parseInt(digits, 10)));
};

/**
 * The sticker series this person's post suggests, or null when it suggests
 * nothing.
 *
 * The server answers it — `core/print_roles.print_role_for`, carried on every
 * roster row as `print_role` — and this only narrows the open string the wire
 * schema states to the two values the dropdown holds. A post the dictionary
 * gained this afternoon answers null here and the person picks, which is the
 * whole contract: the post prefills the role, it never decides it.
 */
export const printRoleOf = (worker: WorkerInfo | undefined): PrintRole | null =>
    worker?.print_role === 'welder' || worker?.print_role === 'solderer' ? worker.print_role : null;

/**
 * What the «Роль» dropdown says about itself.
 *
 * The standing sentence is the last one in all three cases: it is about who
 * changes a post, and that is true whether or not anybody has been picked.
 * The sentence before it says where the value on screen came from — a person's
 * task differs from their post often enough (a solderer sent to the welding
 * bench for a morning) that the prefill has to read as a suggestion.
 */
export const roleHint = (
    hinted: PrintRole | null,
    hasPick: boolean,
    mayAssignPosts = false,
): string => {
    // «Р-15» (24.09.2026): the standing sentence was written when nobody on
    // this screen could change a post. A senior can now — his own trade's
    // posts, for his own people — and sending him to the foreman for something
    // the field beside him does would be the screen lying about itself.
    // Since «Х-7» (07.10.2026) the senior bundles no longer carry the right, so
    // this is a senior the director ticked by hand; everybody else reads the
    // standing sentence again. Default false, so the panel's copy does not move.
    const changed = mayAssignPosts
        ? 'Посаду цієї людини ви змінюєте в полі «Посада».'
        : 'Посаду змінює бригадир або відділ кадрів.';
    if (!hasPick) return changed;
    if (hinted) {
        return `Роль підставлено з посади — «${ROLE_LABELS[hinted]}». Змініть, якщо сьогодні він робить інше. ${changed}`;
    }
    return `Посада не каже, яка це етикетка. Оберіть роль самі. ${changed}`;
};
