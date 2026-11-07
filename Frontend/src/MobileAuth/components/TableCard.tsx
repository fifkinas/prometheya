import { useMutation, useQuery, useQueryClient, type UseQueryResult } from '@tanstack/react-query';
import { ArrowLeftRight, BookOpen, ChevronRight } from 'lucide-react';

import { authApi, type MyTable } from '@/api/authService';
import { authKeys } from '@/api/queryKeys';
import { productionApi } from '@/api/production.api';
import { Button } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';
import { formatKyivMoment } from '@/features/workplace/kyivTime';
import { refusalText } from '@/features/workplace/useTakeTable';
import { todayKyivISO } from '@/lib/date';

interface TableCardProps {
    table: UseQueryResult<MyTable, unknown>;
    /** The full «Стіл» page — the print form, the latest scan, the printer. */
    onOpenTable: () => void;
    /** The doors to a table: the camera, the code, the hall plan. */
    onTakeTable: () => void;
    /** Today's instructions, on the article in hand when there is one. */
    onOpenInstructions: () => void;
    /** The table was let go from this card. */
    onReleased: () => void;
}

/**
 * «Стіл» on the phone's first screen («Р-27» pass 2, S3b).
 *
 * The table's name one type step above the card's title, as the approved
 * picture drew it: seated, it is the thing the person came to the phone for.
 * The body opens the full page (`TableTab`); «Пересісти» opens the doors to
 * another table, and «Звільнити стіл» lets this one go exactly as the full
 * page does — the same route, no confirm, the refusal said in the server's
 * words. The instructions, a tab of their own until now, are a line at the
 * foot, named by the article on the table when the table has one.
 */
export function TableCard({
    table,
    onOpenTable,
    onTakeTable,
    onOpenInstructions,
    onReleased,
}: TableCardProps) {
    const queryClient = useQueryClient();
    const today = todayKyivISO();
    // The cabinet's own copy of today, shared with «Сьогодні»: the newest
    // scan at this table is the line that says the scanner is working.
    const production = useQuery({
        queryKey: authKeys.myProduction(today),
        queryFn: () => authApi.getMyProduction(today),
        staleTime: 30_000,
    });
    const release = useMutation({
        mutationFn: () => productionApi.release(),
        onSuccess: () => {
            void queryClient.invalidateQueries({ queryKey: authKeys.myTable() });
            onReleased();
        },
    });

    const binding = table.data?.binding ?? null;
    const article = table.data?.current_battery?.name ?? null;

    let body;
    if (binding) {
        const here = (production.data?.events ?? []).filter(
            (event) => event.workplace_code === binding.workplace.code,
        );
        const latest = here.reduce<string | null>(
            (max, event) => (max === null || event.scanned_at > max ? event.scanned_at : max),
            null,
        );
        const line = [
            binding.bound_at && `за столом з ${formatKyivMoment(binding.bound_at)}`,
            latest ? `останній скан ${formatKyivMoment(latest)}` : 'сканів тут ще немає',
        ]
            .filter(Boolean)
            .join(' · ');
        body = (
            <>
                <button
                    type="button"
                    onClick={onOpenTable}
                    className="-mx-1 flex min-w-0 items-center gap-2 rounded-md px-1 py-1 text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                >
                    <span className="flex min-w-0 flex-1 flex-col gap-1">
                        <span
                            data-tname
                            className="text-[26px] leading-tight font-bold tracking-[-0.015em] break-words text-ink"
                        >
                            {binding.workplace.label_uk}
                        </span>
                        <span className="text-[15px] leading-snug text-ink-muted tabular-nums">
                            {line}
                        </span>
                    </span>
                    <ChevronRight
                        size={20}
                        aria-hidden="true"
                        className="shrink-0 text-ink-subtle"
                    />
                </button>
                {binding.moved_from && (
                    <p role="status" className="m-0 text-sm font-semibold text-warning">
                        {`Вас переміщено зі столу «${binding.moved_from.label_uk}».`}
                    </p>
                )}
                <div className="flex flex-wrap items-center gap-2.5">
                    <Button size="md" onClick={onTakeTable} className="min-h-11">
                        <ArrowLeftRight size={18} aria-hidden="true" />
                        Пересісти
                    </Button>
                    <Button
                        size="md"
                        variant="ghost"
                        className="min-h-11"
                        isLoading={release.isPending}
                        onClick={() => release.mutate()}
                    >
                        Звільнити стіл
                    </Button>
                </div>
                {release.isError && (
                    <p role="alert" className="m-0 text-sm font-semibold text-danger">
                        {stationErrorText(release.error)}
                    </p>
                )}
            </>
        );
    } else if (table.data) {
        body = (
            <>
                <h3 className="m-0 text-xl leading-tight font-bold text-ink">
                    Ви зараз не за столом
                </h3>
                <p className="m-0 text-[15px] leading-snug text-ink-muted">
                    Камера, код стола або схема цеху.
                </p>
                <div>
                    <Button size="md" onClick={onTakeTable} className="min-h-11">
                        Взяти стіл
                    </Button>
                </div>
            </>
        );
    } else if (table.error) {
        // «СК-24»: off the floor the table block answers 403 with what to do.
        body = (
            <>
                <p role="alert" className="m-0 text-[15px] leading-relaxed font-semibold text-ink">
                    {refusalText(
                        table.error,
                        'Спочатку відскануйте код зі столу — так завод бачить, що ви тут',
                    )}
                </p>
                <div>
                    <Button
                        variant="secondary"
                        size="md"
                        className="min-h-11"
                        onClick={() => void table.refetch()}
                        isLoading={table.isFetching}
                    >
                        Спробувати ще раз
                    </Button>
                </div>
            </>
        );
    } else {
        body = <p className="m-0 text-[15px] text-ink-muted">Перевіряємо, чи ви за столом…</p>;
    }

    return (
        <section
            aria-label="Стіл"
            data-card="table"
            className="flex min-w-0 flex-col gap-2.5 rounded-lg border border-line bg-surface px-4 py-3.5"
        >
            <h2 className="m-0 text-[11px] leading-tight font-semibold tracking-[0.08em] text-ink-subtle uppercase">
                Стіл
            </h2>
            {body}
            <button
                type="button"
                onClick={onOpenInstructions}
                className="-mx-1 inline-flex min-h-11 items-center gap-2 self-start rounded-md px-1 text-[15px] font-semibold text-accent-text focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
            >
                <BookOpen size={18} aria-hidden="true" />
                {binding && article ? `Інструкція ${article}` : 'Інструкції'}
            </button>
        </section>
    );
}
