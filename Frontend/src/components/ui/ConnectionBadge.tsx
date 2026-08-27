interface ConnectionBadgeProps {
    isLive: boolean;
    isError: boolean;
    updatedAt: number | undefined; // dataUpdatedAt from the dashboard query
}

/**
 * Surfaces what useDashboardChannel/useDirectorData already know.
 *
 * `h-9` is not decoration: this sits in a row of `size="sm"` buttons, and a
 * bare text run between two bordered boxes gave the header three different
 * heights and no common edge. Same box, same gap, one line.
 *
 * Below `sm` the dot is the whole badge — a coloured dot is legible at a
 * glance and the words are what will not fit beside a title on a phone. The
 * sentence stays in the accessibility tree either way, so `role="status"`
 * still announces «Немає зв'язку» when the socket drops.
 */
const BADGE = 'flex h-9 items-center gap-1.5 px-1 text-sm font-semibold';
const DOT = 'h-1.5 w-1.5 shrink-0 rounded-full';
const WORDS = 'sr-only sm:not-sr-only';

export function ConnectionBadge({ isLive, isError, updatedAt }: ConnectionBadgeProps) {
    if (isError) {
        return (
            <span className={`${BADGE} text-danger`} role="status">
                <span aria-hidden="true" className={`${DOT} bg-danger`} />
                <span className={WORDS}>Немає зв'язку</span>
            </span>
        );
    }
    if (isLive) {
        return (
            <span className={`${BADGE} text-success`} role="status">
                <span aria-hidden="true" className={`${DOT} animate-pulse bg-success`} />
                <span className={WORDS}>Наживо</span>
            </span>
        );
    }
    const time = updatedAt
        ? new Date(updatedAt).toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit' })
        : '—';
    return (
        <span className={`${BADGE} font-normal text-ink-subtle`} role="status">
            <span aria-hidden="true" className={`${DOT} bg-line-strong`} />
            <span className={WORDS}>Оновлено {time}</span>
        </span>
    );
}
