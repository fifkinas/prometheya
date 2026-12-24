import { useInfiniteQuery } from '@tanstack/react-query';

import { audioApi } from '@/api/audio.api';
import { audioKeys } from '@/api/queryKeys';
import { Button, LoadFailed, Skeleton } from '@/components/ui';

import { journalRow } from './slotPlays';

/** An announcement plays on the minute, and an open journal should show it. */
const REFRESH_MS = 60_000;

const HEAD = 'px-3 py-2 text-left text-xs font-semibold text-ink-muted whitespace-nowrap';
const CELL = 'px-3 py-2 align-top text-sm';

/**
 * «Журнал відтворень» («ОГ-1»): every announcement that was sent to the
 * speakers, newest first, fifty at a time. By the schedule, by «У цех» and
 * free text alike, the failed ones with their cause.
 *
 * Lives inside a fold and is mounted when it is opened, so the tab does not
 * read it on every visit. A table: six short facts a row, compared down the
 * columns. A phone scrolls it sideways inside its own box.
 */
export default function PlaysJournal() {
    const journal = useInfiniteQuery({
        queryKey: audioKeys.plays(),
        queryFn: ({ pageParam }) => audioApi.getPlays(pageParam),
        initialPageParam: null as number | null,
        getNextPageParam: (last) => (last.has_more ? (last.rows.at(-1)?.id ?? null) : null),
        refetchInterval: REFRESH_MS,
    });

    if (journal.isPending) return <Skeleton lines={3} />;
    if (journal.isError) {
        return (
            <LoadFailed
                text="Не вдалося завантажити журнал відтворень."
                onRetry={() => void journal.refetch()}
            />
        );
    }

    const rows = journal.data.pages.flatMap((page) => page.rows);
    if (rows.length === 0) {
        return (
            <p className="m-0 text-sm text-ink-muted">
                Записів ще немає. Рядок з&apos;явиться після першого оголошення.
            </p>
        );
    }

    return (
        <>
            <div className="overflow-x-auto">
                <table className="w-full min-w-[44rem] border-collapse">
                    <thead>
                        <tr className="border-b border-line">
                            <th className={HEAD}>Дата</th>
                            <th className={HEAD}>Час</th>
                            <th className={HEAD}>Текст</th>
                            <th className={HEAD}>Запуск</th>
                            <th className={HEAD}>Результат</th>
                            <th className={HEAD}>Пристрій</th>
                        </tr>
                    </thead>
                    <tbody>
                        {rows.map((play) => {
                            const row = journalRow(play);
                            return (
                                <tr key={play.id} className="border-b border-line last:border-b-0">
                                    <td className={`${CELL} text-ink tabular-nums`}>{row.day}</td>
                                    <td className={`${CELL} text-ink tabular-nums`}>{row.clock}</td>
                                    <td className={`${CELL} text-ink`}>{row.text}</td>
                                    <td className={`${CELL} whitespace-nowrap text-ink-muted`}>
                                        {row.source}
                                    </td>
                                    <td
                                        className={`${CELL} ${play.ok ? 'text-ink-muted' : 'text-danger'}`}
                                    >
                                        {row.outcome}
                                    </td>
                                    <td className={`${CELL} text-ink-muted`}>{row.device}</td>
                                </tr>
                            );
                        })}
                    </tbody>
                </table>
            </div>
            {journal.hasNextPage && (
                <Button
                    variant="secondary"
                    size="sm"
                    className="mt-3"
                    isLoading={journal.isFetchingNextPage}
                    onClick={() => void journal.fetchNextPage()}
                >
                    Показати ще 50
                </Button>
            )}
        </>
    );
}
