interface ConnectionBadgeProps {
    isLive: boolean;
    isError: boolean;
    updatedAt: number | undefined; // dataUpdatedAt from the dashboard query
    /**
     * At the foot of the panel's rail («Р-27d» 3d-5): 96 px wide, so under the
     * `rail:` variant the dot stands over the words and they may take a second
     * line. In the sidebar the same element stays one line.
     */
    rail?: boolean;
}

/**
 * Surfaces what useDashboardChannel/useDirectorData already know — and only
 * when something is wrong («Р-27e», the owner 11.11.2026). Live data is the
 * normal state and says nothing: the badge renders nothing then. It speaks
 * when the link is lost («Немає зв'язку») or the data is stale
 * («Оновлено HH:MM»).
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

const RAIL =
    'rail:h-auto rail:flex-col rail:justify-center rail:gap-1 rail:px-0 rail:text-center rail:text-xs rail:leading-tight';

export function ConnectionBadge({
    isLive,
    isError,
    updatedAt,
    rail = false,
}: ConnectionBadgeProps) {
    const box = rail ? `${BADGE} ${RAIL}` : BADGE;
    if (isError) {
        return (
            <span className={`${box} text-danger`} role="status">
                <span aria-hidden="true" className={`${DOT} bg-danger`} />
                <span className={WORDS}>Немає зв'язку</span>
            </span>
        );
    }
    if (isLive) return null;
    const time = updatedAt
        ? new Date(updatedAt).toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit' })
        : '—';
    return (
        <span className={`${box} font-normal text-ink-subtle`} role="status">
            <span aria-hidden="true" className={`${DOT} bg-line-strong`} />
            <span className={WORDS}>Оновлено {time}</span>
        </span>
    );
}
