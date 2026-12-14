import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { ApiError } from '@/api/client';
import { orderDraftsApi } from '@/api/orderDrafts.api';
import { orderKeys } from '@/api/queryKeys';
import { Button, LoadFailed, Skeleton, useConfirm, useToast } from '@/components/ui';
import { draftsQuery } from '@/features/panel/queries/orderDrafts';
import { stationErrorText } from '@/features/stations/stationErrors';
import { formatFullDate } from '@/lib/date';

import { kyivDayClock } from '../../production/kyivClock';
import { ArticleName } from '../ArticleName';
import { listLocal, removeLocal } from '../form/draftStore';
import { pieces } from '../words';
import { draftRows, type DraftListRow } from './draftRows';

const ROW =
    '@4xl:grid @4xl:grid-cols-[minmax(0,1fr)_minmax(17rem,1.6fr)_5.5rem_9.5rem_14.5rem] @4xl:gap-x-4';

const NO_CUSTOMER = 'Клієнта не вказано';

/**
 * «Чернетки» («ЗВ-8»): the new orders this person began and has not placed,
 * the newest change first. A copy only this browser holds stands in the same
 * list and says so: it is the one that would be lost.
 */
export function DraftsList({
    owner,
    onOpen,
}: {
    owner: string | null;
    onOpen: (token: string) => void;
}) {
    const queryClient = useQueryClient();
    const confirm = useConfirm();
    const toast = useToast();
    const stored = useQuery({ ...draftsQuery(), refetchOnWindowFocus: true });
    // Read through the cache, so the word that refreshes the server's list
    // refreshes this browser's too; it needs no network.
    const local = useQuery({
        queryKey: orderKeys.localDrafts(owner),
        queryFn: () => listLocal(owner),
        networkMode: 'always',
    });
    const rows = draftRows(stored.data ?? [], local.data ?? []);

    const remove = useMutation({
        mutationFn: async (row: DraftListRow) => {
            if (row.stored) {
                try {
                    await orderDraftsApi.remove(row.token);
                } catch (error) {
                    // Gone already, from the other computer or with its order.
                    if (!(error instanceof ApiError && error.status === 404)) throw error;
                }
            }
            removeLocal(owner, row.token);
        },
        onSuccess: () => {
            void queryClient.invalidateQueries({ queryKey: orderKeys.drafts() });
            void queryClient.invalidateQueries({ queryKey: orderKeys.counts() });
            toast.success('Чернетку видалено');
        },
        onError: (error: Error) =>
            toast.error(`Чернетку не видалено. ${stationErrorText(error)}`, 6000),
    });

    const askRemove = async (row: DraftListRow) => {
        const what = [row.customer || NO_CUSTOMER, row.items].filter(Boolean).join(': ');
        const yes = await confirm({
            title: 'Видалити чернетку?',
            message: `${what}. Повернути її не можна.`,
            confirmLabel: 'Видалити чернетку',
            danger: true,
        });
        if (yes) remove.mutate(row);
    };

    if (stored.isPending && rows.length === 0) {
        return <Skeleton lines={3} className="h-[120px]" />;
    }
    return (
        <div className="flex flex-col gap-4">
            {stored.isError && (
                <LoadFailed
                    text={`Чернетки не завантажилися: ${stationErrorText(stored.error)}`}
                    onRetry={() => void stored.refetch()}
                    busy={stored.isFetching}
                />
            )}
            {rows.length === 0 && !stored.isError && (
                <p className="m-0 text-sm text-ink-muted">
                    Чернеток немає. Незавершене нове замовлення зберігається тут саме.
                </p>
            )}
            {rows.length > 0 && (
                <>
                    <p className="m-0 text-sm text-ink-muted">
                        Чернетки бачите лише ви. Завод дізнається про замовлення, коли його
                        розміщено.
                    </p>
                    <div role="table" aria-label="Чернетки" className="@container">
                        <div
                            role="row"
                            className={`hidden border-b border-line pb-2 text-sm font-semibold text-ink-muted ${ROW}`}
                        >
                            <span role="columnheader">Клієнт</span>
                            <span role="columnheader">Що замовляємо</span>
                            <span role="columnheader" className="text-right">
                                Разом
                            </span>
                            <span role="columnheader">Остання зміна</span>
                            <span role="columnheader">
                                <span className="sr-only">Дія</span>
                            </span>
                        </div>
                        {rows.map((row) => (
                            <div
                                key={row.token}
                                role="row"
                                className={`flex flex-col gap-2 border-b border-line py-3 last:border-b-0 ${ROW}`}
                            >
                                <div role="cell" className="min-w-0">
                                    <p className="m-0 text-base font-semibold wrap-break-word text-ink">
                                        {row.customer || NO_CUSTOMER}
                                    </p>
                                    <p className="m-0 text-sm text-ink-muted">
                                        {row.due
                                            ? `термін ${formatFullDate(row.due)}`
                                            : 'термін не вказано'}
                                    </p>
                                </div>
                                <div role="cell" className="flex min-w-0 flex-col gap-1">
                                    {row.lines.length === 0 && (
                                        <span className="text-sm text-ink-muted">
                                            виробів ще немає
                                        </span>
                                    )}
                                    {row.lines.map((line) => (
                                        <ArticleName
                                            key={line.article}
                                            batteryId={null}
                                            article={line.article}
                                            quantity={line.quantity}
                                        />
                                    ))}
                                </div>
                                <div
                                    role="cell"
                                    className="text-sm font-semibold whitespace-nowrap text-ink @4xl:text-right"
                                >
                                    {row.total > 0 && `${pieces(row.total)} шт`}
                                </div>
                                <div role="cell" className="min-w-0 text-sm text-ink-muted">
                                    {row.at && (
                                        <p className="m-0">змінено {kyivDayClock(row.at)}</p>
                                    )}
                                    {row.only && (
                                        <p className="m-0 text-warning">
                                            {row.refusal
                                                ? `Лише в цьому браузері: ${row.refusal}`
                                                : 'Лише в цьому браузері'}
                                        </p>
                                    )}
                                </div>
                                <div role="cell" className="flex flex-wrap gap-2 @4xl:justify-end">
                                    <Button
                                        variant="secondary"
                                        size="sm"
                                        onClick={() => onOpen(row.token)}
                                        aria-label={`Продовжити: ${row.customer || NO_CUSTOMER}`}
                                    >
                                        Продовжити
                                    </Button>
                                    <Button
                                        variant="ghost"
                                        size="sm"
                                        isLoading={
                                            remove.isPending && remove.variables.token === row.token
                                        }
                                        onClick={() => void askRemove(row)}
                                        aria-label={`Видалити: ${row.customer || NO_CUSTOMER}`}
                                    >
                                        Видалити
                                    </Button>
                                </div>
                            </div>
                        ))}
                    </div>
                </>
            )}
        </div>
    );
}
