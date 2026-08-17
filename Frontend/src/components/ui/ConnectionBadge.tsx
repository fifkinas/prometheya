interface ConnectionBadgeProps {
    isLive: boolean;
    isError: boolean;
    updatedAt: number | undefined; // dataUpdatedAt from the dashboard query
}

/** Surfaces what useDashboardChannel/useDirectorData already know. */
export function ConnectionBadge({ isLive, isError, updatedAt }: ConnectionBadgeProps) {
    if (isError) {
        return (
            <span
                className="flex items-center gap-1.5 text-sm font-semibold text-danger"
                role="status"
            >
                <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-danger" />
                Немає зв'язку
            </span>
        );
    }
    if (isLive) {
        return (
            <span
                className="flex items-center gap-1.5 text-sm font-semibold text-success"
                role="status"
            >
                <span
                    aria-hidden="true"
                    className="h-1.5 w-1.5 animate-pulse rounded-full bg-success"
                />
                Наживо
            </span>
        );
    }
    const time = updatedAt
        ? new Date(updatedAt).toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit' })
        : '—';
    return (
        <span className="flex items-center gap-1.5 text-sm text-ink-subtle" role="status">
            <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-line-strong" />
            Оновлено {time}
        </span>
    );
}
