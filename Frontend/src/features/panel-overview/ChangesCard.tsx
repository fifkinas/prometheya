import type { UseQueryResult } from '@tanstack/react-query';

import type { ChangeEntry, ChangesList } from '@/api/changes.api';
import { Skeleton } from '@/components/ui';

import { DESKTOP_LINES, PHONE_LINES, dayMonth, readFailure, visibleChanges } from './overviewWords';
import { CardLink, CardNote, OverviewCard, RetryButton } from './parts';

function More({
    n,
    onOpen,
    className,
}: {
    n: number;
    onOpen?: (() => void) | undefined;
    className: string;
}) {
    if (n === 0) return null;
    const words = `ще ${String(n)}`;
    return (
        <li className={`px-4 py-1.5 text-[13px] ${className}`}>
            {onOpen ? (
                <button
                    type="button"
                    onClick={onOpen}
                    className="font-semibold text-accent-text hover:underline focus-visible:outline-2 focus-visible:outline-accent"
                >
                    {words}
                </button>
            ) : (
                <span className="text-ink-subtle">{words}</span>
            )}
        </li>
    );
}

/**
 * «Нововведення»: the newest lines of the panel's own list, the same read the
 * strip above the sections polls every five minutes. The desktop shows five
 * and the phone three; «ще N» counts what is left, and opens the section
 * when the panel gave a way there.
 */
export default function ChangesCard({
    changes,
    onOpenAll,
}: {
    changes: Pick<
        UseQueryResult<ChangesList>,
        'data' | 'isPending' | 'isError' | 'dataUpdatedAt' | 'refetch'
    >;
    onOpenAll?: (() => void) | undefined;
}) {
    const { stale, failed } = readFailure(changes, 'нововведення');
    const aside = onOpenAll ? <CardLink label="Усі" onClick={onOpenAll} /> : undefined;

    let body;
    if (changes.isPending) {
        body = (
            <div className="px-4 pb-3">
                <Skeleton lines={3} className="h-5 w-full" />
            </div>
        );
    } else if (failed || !changes.data) {
        body = (
            <>
                <CardNote tone="danger">
                    {failed ?? 'Сервер не відповів: нововведення не прочитано.'}
                </CardNote>
                <RetryButton onClick={() => void changes.refetch()} />
            </>
        );
    } else if (changes.data.entries.length === 0) {
        body = <CardNote>Нововведень ще немає.</CardNote>;
    } else {
        const sections = new Map(changes.data.sections.map((s) => [s.id, s.label]));
        const { shown } = visibleChanges(changes.data.entries, DESKTOP_LINES);
        const total = changes.data.entries.length;
        const line = (entry: ChangeEntry, index: number) => {
            const section = sections.get(entry.section);
            return (
                <li
                    key={`${entry.at}-${String(index)}`}
                    data-phone-hidden={index >= PHONE_LINES ? 'true' : undefined}
                    className={`grid grid-cols-[44px_minmax(0,1fr)] gap-2 border-t border-line px-4 py-[7px] text-[13.5px] leading-snug first:border-t-0 [@media(max-height:820px)]:py-[3px] ${index >= PHONE_LINES ? 'hidden md:grid' : ''}`}
                >
                    <span className="text-ink-subtle tabular-nums">
                        {dayMonth(entry.at.slice(0, 10))}
                    </span>
                    <span className="min-w-0 truncate text-ink">
                        {section && <span className="font-semibold">{section}: </span>}
                        {entry.text}
                    </span>
                </li>
            );
        };
        body = (
            <>
                {stale && <CardNote>{stale}</CardNote>}
                <ul className="m-0 min-h-0 flex-1 list-none overflow-y-auto p-0">
                    {shown.map(line)}
                    <More
                        n={visibleChanges(changes.data.entries, PHONE_LINES).more}
                        onOpen={onOpenAll}
                        className="md:hidden"
                    />
                    <More
                        n={Math.max(0, total - DESKTOP_LINES)}
                        onOpen={onOpenAll}
                        className="hidden md:block"
                    />
                </ul>
            </>
        );
    }

    return (
        <OverviewCard id="changes" title="Нововведення" aside={aside}>
            {body}
        </OverviewCard>
    );
}
