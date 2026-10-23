/**
 * The two date shapes the «Доступи та офбординг» card and the checklists use:
 * a moment with its hour (a step done, a list closed) and a plain day (the last
 * «пароль змінено» mark). Kept apart from the components so fast refresh holds.
 */

export function stamp(iso: string | null): string {
    if (!iso) return '';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '';
    return d.toLocaleString('uk-UA', {
        day: '2-digit',
        month: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
    });
}

export function day(iso: string | null): string {
    if (!iso) return '';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '';
    return d.toLocaleDateString('uk-UA', { day: '2-digit', month: '2-digit', year: 'numeric' });
}
