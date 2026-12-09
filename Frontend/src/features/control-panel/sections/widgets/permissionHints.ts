import type { ReactNode } from 'react';

/**
 * One row of the rights matrix, already decided.
 *
 * The matrix is shared by four screens that answer the same question under
 * different rules — a bundle in «Системні ролі», a post in «Права посади»,
 * a person in the dossier, a bundle's panel sections — so the rules stay with
 * each caller and the rows arrive here as data. A presentational file cannot
 * grow a second opinion about who may hand out what.
 */
export interface PermissionMatrixRow {
    code: string;
    label: string;
    checked: boolean;
    disabled: boolean;
    /** Why the row is grey, said under the label instead of met as a 403. */
    description?: ReactNode;
    /** «змінено вручну» beside a personal deviation from the post's base. */
    badge?: string;
    /** The heading the row is drawn under («Ч-2») — a group's `code`. */
    group?: string;
    /** The rows this one does nothing without («Ч-3»), by code. */
    requires?: readonly string[];
    /** A requirement that holds back one part only: code → «для …» words. */
    requiresPartial?: Readonly<Record<string, string>>;
    /** Where the right acts, when that depends on something no switch shows. */
    condition?: string | null;
}

/** A heading of the matrix («Ч-2»): what its rights open, in one sentence. */
export interface PermissionMatrixGroup {
    code: string;
    label: string;
    description: string;
    /** Information rows: a door the tab explains and no switch opens. */
    notes?: readonly { label: string; description: string }[] | undefined;
}

/** The door every section of the control panel is drawn behind. */
const PANEL_DOOR = 'access_control_panel';

const quoted = (labels: readonly string[]) => labels.map((l) => `«${l}»`).join(', ');

/** «Ч-3»: the hint under a right that is on and cannot act yet. */
export function missingHint(missingLabels: readonly string[]): string {
    return `Увімкнено, але не діє: потрібно ${quoted(missingLabels)}`;
}

/** «Ч-3»: the hint under a right that acts, with one part held back. */
export function partialHint(part: string, label: string): string {
    return `Діє не повністю: для ${part} потрібно ще «${label}»`;
}

/** «Ч-3»: the one hint under the panel door turned off while sections stay on. */
export function doorHint(dependentLabels: readonly string[]): string {
    return `Без панелі не діятимуть: ${dependentLabels.join(', ')}`;
}

interface RowHints {
    /** The sentence under each row that has one. */
    byCode: Map<string, string>;
    /** The rows another row is waiting for — outlined while it waits. */
    outlined: Set<string>;
}

/**
 * Every hint the matrix draws, worked out from the rows as they stand.
 *
 * Client-side and from the rows alone, so a hint appears the moment a switch
 * is flipped and goes the moment the requirement is met or the switch is
 * off. The save is never refused for it: a right without its prerequisite is
 * a legal state, only a useless one, and the server writes nothing about it.
 * A requirement with no row on this screen is ignored — the matrix cannot
 * point at a switch it does not draw.
 */
export function hintsFor(rows: readonly PermissionMatrixRow[]): RowHints {
    const byCodeRow = new Map(rows.map((row) => [row.code, row]));
    const isOn = (code: string) => byCodeRow.get(code)?.checked === true;
    const byCode = new Map<string, string>();
    const outlined = new Set<string>();

    for (const row of rows) {
        if (!row.checked || !row.requires) continue;
        const missing = row.requires.filter((code) => byCodeRow.has(code) && !isOn(code));
        if (missing.length === 0) continue;
        missing.forEach((code) => outlined.add(code));
        const hard = missing.filter((code) => !row.requiresPartial?.[code]);
        const labelOf = (code: string) => byCodeRow.get(code)?.label ?? code;
        const [first] = missing;
        if (hard.length > 0) {
            byCode.set(row.code, missingHint(hard.map(labelOf)));
        } else if (first) {
            byCode.set(row.code, partialHint(row.requiresPartial?.[first] ?? '', labelOf(first)));
        }
    }

    const door = byCodeRow.get(PANEL_DOOR);
    if (door && !door.checked) {
        const dependents = rows.filter((row) => row.checked && row.requires?.includes(PANEL_DOOR));
        if (dependents.length > 0) {
            byCode.set(PANEL_DOOR, doorHint(dependents.map((row) => row.label)));
        }
    }
    return { byCode, outlined };
}

/**
 * A row's grouping and hint data straight from the server's description of
 * the right — spread into a row by every screen that draws the matrix, so the
 * four of them read the catalogue the same way.
 */
export function catalogFields(permission: {
    group?: string | undefined;
    requires?: string[] | undefined;
    requires_partial?: Record<string, string> | undefined;
    condition_uk?: string | null | undefined;
}): Pick<PermissionMatrixRow, 'group' | 'requires' | 'requiresPartial' | 'condition'> {
    return {
        ...(permission.group !== undefined && { group: permission.group }),
        ...(permission.requires !== undefined && { requires: permission.requires }),
        ...(permission.requires_partial !== undefined && {
            requiresPartial: permission.requires_partial,
        }),
        ...(permission.condition_uk ? { condition: permission.condition_uk } : {}),
    };
}

/** The programmer's pair on any bundle but his — the server's own sentence. */
export const PROGRAMMER_ONLY_REASON = 'Це право тримає лише «Програміст»; іншим його не видають.';

/** «ЗВ-4»: the server's own sentence (`role_registry.EXTERNAL_ONLY_REFUSAL`). */
export const EXTERNAL_ONLY_REASON =
    'Право «Бачить цех наживо» ставиться лише на посаду зовнішнього партнера — завод бачить цех у своїх розділах';

/**
 * Why a bundle editor may not tick this right on the bundle it is editing,
 * or undefined («Ч-2»).
 *
 * The rank-5 keys stand only on a bundle of rank 5 and up (`role_service`
 * refuses the save otherwise, in these words), and the programmer's pair only
 * on «Програміст». A ticked row is never blocked: taking a key off stays open.
 */
export function bundleBlock(
    permission: {
        min_rank?: number | null | undefined;
        programmer_only?: boolean | undefined;
        external_only?: boolean | undefined;
    },
    {
        rank,
        checked,
        isProgrammer,
        isExternal = false,
    }: { rank: number; checked: boolean; isProgrammer: boolean; isExternal?: boolean },
): string | undefined {
    if (checked) return undefined;
    if (permission.programmer_only && !isProgrammer) return PROGRAMMER_ONLY_REASON;
    if (permission.external_only && !isExternal) return EXTERNAL_ONLY_REASON;
    const floor = permission.min_rank;
    if (floor != null && rank < floor) {
        return (
            `Ключ обслуговування: стоїть лише на наборі прав рівня ${floor} і вище. ` +
            `Підніміть рівень набору до ${floor}.`
        );
    }
    return undefined;
}
