/**
 * Mirrors SUPERVISOR_RANK in core/role_registry.py: from this step up a bundle
 * sees every section its rights open («Р-16», 24.09.2026), and the server
 * refuses a list on it. Here only so the field says so instead of offering a
 * list the save would bounce.
 */
export const SECTIONS_OPEN_FROM_RANK = 5;

/** One answer spelled one way: the server stores the list in nav order. */
export const sameSections = (a: readonly string[] | null, b: readonly string[] | null): boolean =>
    a === null || b === null
        ? a === b
        : a.length === b.length && a.every((id, index) => id === b[index]);
