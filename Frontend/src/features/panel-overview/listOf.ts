/**
 * An answer's list, or an empty one when the answer has none. `validate()`
 * only warns on a contract mismatch and hands the raw body on, so a list the
 * types promise may arrive as `undefined` or an object; read through here, a
 * malformed answer empties its own card instead of taking the panel down.
 */
export function listOf<T>(value: readonly T[] | null | undefined): T[] {
    if (!Array.isArray(value)) return [];
    // A copy: callers may sort it, and the cache's answer stays as it came.
    const list: T[] = [];
    for (const item of value as readonly T[]) list.push(item);
    return list;
}
