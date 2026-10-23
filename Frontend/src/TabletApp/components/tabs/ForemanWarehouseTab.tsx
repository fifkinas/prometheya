import { useState } from 'react';
import { ArrowUpFromLine, Undo2 } from 'lucide-react';

import type { ForemanMove, ForemanMoveKind } from '@/api/foreman.api';
import { Badge, Button, EmptyState, Skeleton } from '@/components/ui';
import { amount as quantityWords } from '@/features/control-panel/sections/orders/amount';
import { useForemanWarehousesQuery, useMyMovesQuery } from '@/features/foreman/api/foremanQueries';
import { stationErrorText } from '@/features/stations/stationErrors';
import ForemanMoveModal from '@/TabletApp/components/modals/ForemanMoveModal';

/** How a line of «Мої рухи» names its movement — the button's own words. */
const WORDS: Record<ForemanMove['tx_type'], string> = {
    OUT: 'Взяв зі складу',
    RETURN: 'Повернув на склад',
};

/**
 * «23.10 14:05» in Kyiv time, whatever the phone's zone. No year: the list
 * covers the last three months at most.
 */
function when(iso: string | null): string {
    if (!iso) return '—';
    return new Date(iso).toLocaleString('uk-UA', {
        timeZone: 'Europe/Kyiv',
        day: '2-digit',
        month: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
    });
}

/**
 * «Склад» on the foreman panel («Ж-4b»): what he took and what he brought
 * back, recorded by himself, and his last twenty such records.
 */
export default function ForemanWarehouseTab() {
    const [open, setOpen] = useState<ForemanMoveKind | null>(null);
    const moves = useMyMovesQuery();
    const warehouses = useForemanWarehousesQuery();
    // With one warehouse every line would repeat its name.
    const namesWarehouse = (warehouses.data?.length ?? 0) > 1;

    return (
        <div className="space-y-4">
            {open && <ForemanMoveModal kind={open} onClose={() => setOpen(null)} />}

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <Button variant="outline" size="lg" onClick={() => setOpen('take')}>
                    <ArrowUpFromLine size={20} aria-hidden="true" />
                    Взяв зі складу
                </Button>
                <Button variant="outline" size="lg" onClick={() => setOpen('return')}>
                    <Undo2 size={20} aria-hidden="true" />
                    Повернув на склад
                </Button>
            </div>

            <section aria-labelledby="my-moves-title" className="space-y-2">
                <h2 id="my-moves-title" className="text-base font-semibold text-ink">
                    Мої рухи
                </h2>

                {moves.isPending ? (
                    <div className="space-y-2">
                        <Skeleton className="h-16 w-full" />
                        <Skeleton className="h-16 w-full" />
                    </div>
                ) : moves.isError ? (
                    <EmptyState
                        title="Мої рухи не завантажилися"
                        description={stationErrorText(moves.error)}
                        action={
                            <Button onClick={() => void moves.refetch()}>Спробувати ще раз</Button>
                        }
                    />
                ) : moves.data.length === 0 ? (
                    <EmptyState
                        title="Ще нічого не записано"
                        description="Тут будуть ваші останні 20 видач і повернень."
                    />
                ) : (
                    <ul className="space-y-2">
                        {moves.data.map((move) => (
                            <li
                                key={move.id}
                                className="rounded-lg border border-line bg-surface p-3"
                            >
                                <div className="flex min-w-0 items-start justify-between gap-3">
                                    <div className="min-w-0">
                                        <p className="text-xs text-ink-muted">
                                            {WORDS[move.tx_type]} · {when(move.at)}
                                            {namesWarehouse && ` · ${move.warehouse.name}`}
                                        </p>
                                        <p className="break-words text-ink">
                                            <span className="font-semibold">
                                                {quantityWords(
                                                    Math.abs(move.amount),
                                                    move.material.unit,
                                                )}
                                            </span>{' '}
                                            {move.material.name}
                                        </p>
                                        {move.note && (
                                            <p className="break-words text-sm text-ink-muted">
                                                {move.note}
                                            </p>
                                        )}
                                    </div>
                                    <Badge size="sm" tone={move.confirmed ? 'success' : 'neutral'}>
                                        {move.confirmed ? 'Підтверджено' : 'Не підтверджено'}
                                    </Badge>
                                </div>
                            </li>
                        ))}
                    </ul>
                )}
            </section>
        </div>
    );
}
