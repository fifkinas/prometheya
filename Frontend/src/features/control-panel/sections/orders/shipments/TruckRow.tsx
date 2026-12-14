import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import { ordersApi } from '@/api/orders.api';
import { orderKeys } from '@/api/queryKeys';
import type { RegisterTruck } from '@/api/shipments.api';
import { Button, Input, useToast } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';

import { kyivClock, kyivDate } from '../../production/kyivClock';
import { ArticleName } from '../ArticleName';
import { OrderNo } from '../OrderNo';
import { pieces } from '../words';
import { historyLines, linesTotal, truckLines } from './registerWords';
import { TRUCK_COLUMNS } from './truckColumns';

/** «Додати ТТН» in place: one number, written to the truck it belongs to. */
function WaybillAdd({ truck, onDone }: { truck: RegisterTruck; onDone: () => void }) {
    const queryClient = useQueryClient();
    const toast = useToast();
    const [number, setNumber] = useState('');
    const [tried, setTried] = useState(false);
    const save = useMutation({
        mutationFn: () => ordersApi.setWaybill(truck.order.id, truck.id, number.trim()),
        onSuccess: (detail) => {
            queryClient.setQueryData(orderKeys.one(detail.id), detail);
            void queryClient.invalidateQueries({ queryKey: orderKeys.all });
            toast.success(`ТТН додано до відправки № ${truck.number}`);
            onDone();
        },
    });
    return (
        <form
            noValidate
            className="col-span-full flex flex-col gap-2 pt-2 sm:flex-row sm:flex-wrap sm:items-start"
            onSubmit={(event) => {
                event.preventDefault();
                setTried(true);
                if (number.trim() !== '') save.mutate();
            }}
        >
            <div className="min-w-0 flex-1 basis-64">
                <Input
                    label={`Номер ТТН, відправка № ${truck.number} замовлення № ${truck.order.id}`}
                    inputSize="sm"
                    maxLength={40}
                    autoFocus
                    autoComplete="off"
                    value={number}
                    onChange={(event) => setNumber(event.target.value)}
                    hint="До 40 символів. Скан ТТН додають на сторінці замовлення."
                    error={
                        save.error
                            ? stationErrorText(save.error)
                            : tried && number.trim() === ''
                              ? 'Впишіть номер ТТН'
                              : undefined
                    }
                    disabled={save.isPending}
                />
            </div>
            <span className="flex flex-wrap gap-2 sm:pt-6">
                <Button type="submit" size="sm" isLoading={save.isPending}>
                    Зберегти ТТН
                </Button>
                <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    disabled={save.isPending}
                    onClick={onDone}
                >
                    Не зараз
                </Button>
            </span>
        </form>
    );
}

function Waybill({ truck }: { truck: RegisterTruck }) {
    if (truck.waybill_number) {
        return (
            <span className="font-mono text-sm font-semibold wrap-anywhere text-ink">
                {truck.waybill_number}
            </span>
        );
    }
    if (truck.scans > 0) return <span className="text-ink">є скан</span>;
    return (
        <span className={truck.voided ? 'text-ink-muted' : 'font-semibold text-warning'}>
            не додано
        </span>
    );
}

/**
 * One truck of the register («ЗВ-10»). A cancelled one stays, crossed out, with
 * who cancelled it and why, and its pieces are in no sum; a corrected count
 * says under the article what it was.
 */
export function TruckRow({
    truck,
    onOpenOrder,
    onEdit,
}: {
    truck: RegisterTruck;
    onOpenOrder: (id: number) => void;
    onEdit: (truck: RegisterTruck) => void;
}) {
    const [adding, setAdding] = useState(false);
    const lines = truckLines(truck);
    const history = historyLines(truck);
    const out = truck.voided ? 'text-ink-muted line-through' : 'text-ink';
    const closed = truck.order.status === 'cancelled';
    const owesPaper = !truck.waybill_number && truck.scans === 0;
    return (
        <div
            role="row"
            className={`flex flex-col gap-2 border-b border-line py-3 text-sm last:border-b-0 @4xl:items-start ${TRUCK_COLUMNS}`}
        >
            <span role="cell" className={`whitespace-nowrap tabular-nums ${out}`}>
                <span className={truck.voided ? '' : 'font-semibold'}>
                    {truck.sent_at ? kyivDate(truck.sent_at) : 'день невідомий'}
                </span>{' '}
                <span className="text-ink-muted">
                    {truck.sent_at ? kyivClock(truck.sent_at) : ''}
                </span>
            </span>
            <span role="cell" className={`whitespace-nowrap ${out}`}>
                <span className="@4xl:hidden">Відправка </span>№{' '}
                <span className="font-mono tabular-nums">{truck.number}</span>
            </span>
            <span role="cell" className="min-w-0">
                <button
                    type="button"
                    onClick={() => onOpenOrder(truck.order.id)}
                    className={`min-h-8 text-left wrap-break-word hover:underline @4xl:min-h-0 ${out}`}
                >
                    <OrderNo id={truck.order.id} /> {truck.order.customer}
                </button>
            </span>
            <span role="cell" className="flex min-w-0 flex-col gap-1">
                {lines.map((line) => (
                    <span key={line.battery_id} className={truck.voided ? 'line-through' : ''}>
                        <ArticleName
                            batteryId={line.battery_id}
                            article={line.article}
                            quantity={lines.length > 1 ? pieces(line.was) : undefined}
                        />
                    </span>
                ))}
                {history.map((said) => (
                    <span key={said} className="wrap-break-word text-ink-muted">
                        {said}
                    </span>
                ))}
                {truck.note && <span className="wrap-break-word text-ink-muted">{truck.note}</span>}
            </span>
            <span
                role="cell"
                className={`whitespace-nowrap tabular-nums @4xl:text-right ${out} ${truck.voided ? '' : 'font-semibold'}`}
            >
                {pieces(linesTotal(lines))}
                <span className="@4xl:hidden"> шт</span>
            </span>
            <span role="cell" className="min-w-0">
                <span className="text-ink-muted @4xl:hidden">ТТН: </span>
                <Waybill truck={truck} />
            </span>
            <span role="cell" className="min-w-0 wrap-break-word text-ink-muted">
                <span className="@4xl:hidden">Відправив: </span>
                {truck.sent_by_name || 'не записано'}
            </span>
            <span role="cell" className="flex flex-wrap gap-2 @4xl:justify-end">
                {truck.voided ? null : closed ? (
                    <span className="text-ink-muted">замовлення скасовано</span>
                ) : (
                    <>
                        {owesPaper && !adding && (
                            <Button size="sm" variant="secondary" onClick={() => setAdding(true)}>
                                Додати ТТН
                            </Button>
                        )}
                        <Button
                            size="sm"
                            variant="secondary"
                            aria-label={`Змінити відправку № ${truck.number} замовлення № ${truck.order.id}`}
                            onClick={() => onEdit(truck)}
                        >
                            Змінити
                        </Button>
                    </>
                )}
            </span>
            {adding && <WaybillAdd truck={truck} onDone={() => setAdding(false)} />}
        </div>
    );
}
