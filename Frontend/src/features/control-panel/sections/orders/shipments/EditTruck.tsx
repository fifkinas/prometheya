import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus } from 'lucide-react';

import { ordersApi, type OrderDetail, type OrderTruck } from '@/api/orders.api';
import { orderKeys } from '@/api/queryKeys';
import { shipmentsApi, type TruckCorrection } from '@/api/shipments.api';
import { Button, DateField, Input, LoadFailed, Modal, Skeleton, useToast } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';
import { todayKyivISO } from '@/lib/date';

import { ArticleName } from '../ArticleName';
import { OpenBatteryContext } from '../openBattery';
import { whenWho } from '../lists/closedWords';
import { refreshAfterOrderMove } from '../orderMoves';
import { orderTitle, pieces } from '../words';
import {
    truckArticles,
    truckCap,
    truckChange,
    truckForm,
    truckOfOrder,
    typedCount,
    type TruckArticle,
    type TruckChange,
} from './truckEdit';

const REASON_MAX = 300;
const WAYBILL_MAX = 40;

const ROW =
    'sm:grid sm:grid-cols-[minmax(0,1fr)_3.5rem_6.5rem_minmax(0,10rem)] sm:items-center sm:gap-x-4';

/** What the press does, said on it: «Виправити: 1 900 замість 1 920». */
function pressWords({ rows, timeChanged, waybillChanged, noteChanged }: TruckChange): string {
    const [only] = rows;
    if (rows.length === 1 && only) {
        return `Виправити: ${pieces(only.now)} замість ${pieces(only.was)}`;
    }
    if (rows.length > 1) return `Виправити кількість у ${rows.length} виробах`;
    if (timeChanged) return 'Виправити час відправки';
    if (waybillChanged && !noteChanged) return 'Зберегти ТТН';
    if (noteChanged && !waybillChanged) return 'Зберегти примітку';
    return 'Зберегти зміни';
}

/** What the new counts do to the shelf and to the order, as the server settles it. */
function effectWords(order: OrderDetail, { rows }: TruckChange): string | null {
    if (rows.length === 0) return null;
    const delta = rows.reduce((sum, row) => sum + row.now - row.was, 0);
    const moved =
        delta < 0
            ? `${pieces(-delta)} шт повернуться на полицю`
            : delta > 0
              ? `${pieces(delta)} шт підуть із полиці`
              : 'Усього в машині стільки ж';
    if (order.remaining === undefined) return `${moved}.`;
    const left = order.remaining - delta;
    if (order.status === 'placed' && left <= 0) {
        return `${moved}, усе замовлене буде відправлено, і замовлення закриється.`;
    }
    const back =
        order.status === 'shipped' && !order.closed_short && left > 0
            ? ' Замовлення знову стане в роботу.'
            : '';
    return `${moved}, залишиться відправити ${pieces(Math.max(0, left))}.${back}`;
}

function EditTruckForm({
    order,
    truck,
    onClose,
}: {
    order: OrderDetail;
    truck: OrderTruck;
    onClose: () => void;
}) {
    const queryClient = useQueryClient();
    const toast = useToast();
    const edited = truckOfOrder(truck, order.items);
    const [form, setForm] = useState(() => truckForm(edited));
    const [added, setAdded] = useState<TruckArticle[]>([]);
    const [dayReads, setDayReads] = useState(true);
    const [tried, setTried] = useState(false);

    const carried = truckArticles(edited);
    const articles = [
        ...carried,
        ...added.filter((one) => carried.every((line) => line.battery_id !== one.battery_id)),
    ];
    const offered = order.items.filter((item) =>
        articles.every((line) => line.battery_id !== item.battery_id),
    );
    const change = truckChange(edited, form, articles);
    const { blank, emptied, needsReason } = change;
    const body = dayReads ? change.body : null;
    const touched = needsReason || change.waybillChanged || change.noteChanged || blank.length > 0;

    const save = useMutation({
        mutationFn: (correction: TruckCorrection) => shipmentsApi.correct(truck.id, correction),
        onSuccess: (detail) => {
            queryClient.setQueryData(orderKeys.one(detail.id), detail);
            refreshAfterOrderMove(queryClient);
            const turned =
                detail.status === order.status
                    ? ''
                    : detail.status === 'shipped'
                      ? `, замовлення ${orderTitle(order)} закрито`
                      : `, замовлення ${orderTitle(order)} знову в роботі`;
            toast.success(`Відправку № ${truck.number} виправлено${turned}`);
            onClose();
        },
    });

    const count = (battery: number, text: string) =>
        setForm((was) => ({ ...was, counts: { ...was.counts, [battery]: text } }));
    const effect = effectWords(order, change);

    return (
        <form
            noValidate
            className="flex flex-col gap-4"
            onSubmit={(event) => {
                event.preventDefault();
                setTried(true);
                if (body !== null) save.mutate(body);
            }}
        >
            <div role="table" aria-label="Що у відправці">
                <div
                    role="row"
                    className={`hidden border-b border-line pb-2 text-sm font-semibold text-ink-muted ${ROW}`}
                >
                    <span role="columnheader">Виріб</span>
                    <span role="columnheader" className="text-right">
                        Було
                    </span>
                    <span role="columnheader" className="text-right">
                        Стане
                    </span>
                    <span role="columnheader">Скільки можна</span>
                </div>
                {articles.map((line) => {
                    const item = order.items.find((one) => one.battery_id === line.battery_id);
                    const cap = truckCap(line.was, item);
                    const now = typedCount(form.counts[line.battery_id] ?? '');
                    const owed = item?.remaining ?? 0;
                    const shelf = item?.on_shelf ?? 0;
                    const missing = tried && now === null;
                    const over = cap !== null && now !== null && now > cap;
                    return (
                        <div
                            key={line.battery_id}
                            role="row"
                            className={`flex flex-col gap-2 py-3 ${ROW}`}
                        >
                            <span role="cell" className="min-w-0">
                                <ArticleName batteryId={line.battery_id} article={line.article} />
                            </span>
                            <span role="cell" className="text-sm tabular-nums sm:text-right">
                                <span className="text-ink-muted sm:hidden">Було: </span>
                                {line.was === 0 ? 'не було' : pieces(line.was)}
                            </span>
                            <span role="cell">
                                <Input
                                    inputSize="sm"
                                    inputMode="numeric"
                                    autoComplete="off"
                                    aria-label={`Стане: ${line.article}`}
                                    className="tabular-nums sm:text-right"
                                    value={form.counts[line.battery_id] ?? ''}
                                    onChange={(event) => count(line.battery_id, event.target.value)}
                                    onBlur={() => {
                                        if (now !== null) count(line.battery_id, pieces(now));
                                    }}
                                    error={missing ? 'Впишіть кількість' : undefined}
                                    disabled={save.isPending}
                                />
                            </span>
                            <span role="cell" className="text-sm">
                                {cap !== null && (
                                    <span
                                        className={
                                            over
                                                ? 'block font-semibold text-danger'
                                                : 'block text-ink'
                                        }
                                    >
                                        не більше {pieces(cap)}
                                    </span>
                                )}
                                <span className="block text-ink-muted">
                                    у машині {pieces(line.was)},{' '}
                                    {owed < shelf
                                        ? `замовлено ще ${pieces(owed)}`
                                        : `на полиці ще ${pieces(shelf)}`}
                                </span>
                            </span>
                        </div>
                    );
                })}
                {offered.length > 0 && (
                    <div className="flex flex-col items-start gap-1 pt-1">
                        <p className="m-0 text-sm text-ink-muted">
                            Є в замовленні, але не в цій відправці:
                        </p>
                        {offered.map((item) => (
                            <Button
                                key={item.battery_id}
                                type="button"
                                variant="ghost"
                                size="sm"
                                className="max-w-full"
                                onClick={() =>
                                    setAdded((was) => [
                                        ...was,
                                        {
                                            battery_id: item.battery_id,
                                            article: item.article,
                                            was: 0,
                                        },
                                    ])
                                }
                            >
                                <Plus size={16} aria-hidden="true" className="shrink-0" />
                                <span className="min-w-0 truncate" title={item.article}>
                                    Додати {item.article}
                                </span>
                            </Button>
                        ))}
                    </div>
                )}
            </div>

            <div className="grid gap-4 sm:grid-cols-2">
                <DateField
                    label="День відправки"
                    inputSize="sm"
                    value={form.day || null}
                    max={todayKyivISO()}
                    onChange={(day) => setForm((was) => ({ ...was, day: day ?? '' }))}
                    onValidityChange={setDayReads}
                    error={tried && form.day === '' ? 'Впишіть день відправки' : undefined}
                    disabled={save.isPending}
                />
                <Input
                    label="Час"
                    type="time"
                    inputSize="sm"
                    value={form.time}
                    onChange={(event) => setForm((was) => ({ ...was, time: event.target.value }))}
                    error={tried && form.time === '' ? 'Впишіть час відправки' : undefined}
                    disabled={save.isPending}
                />
                <Input
                    label="Номер ТТН"
                    inputSize="sm"
                    maxLength={WAYBILL_MAX}
                    placeholder="ще не додано"
                    value={form.waybill}
                    onChange={(event) =>
                        setForm((was) => ({ ...was, waybill: event.target.value }))
                    }
                    hint="Можна додати пізніше, до 40 символів"
                    disabled={save.isPending}
                />
                <Input
                    label="Примітка"
                    inputSize="sm"
                    maxLength={REASON_MAX}
                    placeholder="номер машини, водій"
                    value={form.note}
                    onChange={(event) => setForm((was) => ({ ...was, note: event.target.value }))}
                    hint="Необов'язково"
                    disabled={save.isPending}
                />
            </div>
            {needsReason && (
                <Input
                    label="Причина виправлення"
                    inputSize="sm"
                    maxLength={REASON_MAX}
                    value={form.reason}
                    onChange={(event) => setForm((was) => ({ ...was, reason: event.target.value }))}
                    hint="Обов'язково, коли змінюється кількість або час. Її прочитають у журналі."
                    error={
                        tried && form.reason.trim() === ''
                            ? 'Напишіть причину виправлення'
                            : undefined
                    }
                    disabled={save.isPending}
                />
            )}

            <div className="flex flex-col gap-3 border-t border-line pt-4">
                <p className="m-0 text-sm text-ink-muted">
                    {emptied ? (
                        <strong className="font-semibold text-warning">
                            Щоб прибрати відправку цілком, відкрийте замовлення {orderTitle(order)}{' '}
                            і натисніть «Скасувати» біля кожного її виробу: там запишеться причина.
                        </strong>
                    ) : effect ? (
                        <>
                            <strong className="font-semibold text-ink">{effect}</strong> Попередня
                            кількість залишиться в історії закресленою. Завод і замовник отримають
                            повідомлення.
                        </>
                    ) : (
                        'Щоб прибрати відправку цілком, скасуйте її вироби на сторінці замовлення.'
                    )}
                </p>
                {save.error && (
                    <p role="alert" className="m-0 text-sm font-semibold text-danger">
                        {stationErrorText(save.error)}
                    </p>
                )}
                <div className="flex flex-wrap gap-3">
                    <Button type="submit" disabled={!touched || emptied} isLoading={save.isPending}>
                        {pressWords(change)}
                    </Button>
                    <Button
                        type="button"
                        variant="ghost"
                        disabled={save.isPending}
                        onClick={onClose}
                    >
                        Не змінювати
                    </Button>
                </div>
            </div>
        </form>
    );
}

/**
 * «Змінити відправку» («ЗВ-11»), from the register and from the order's page
 * alike: the order is read again, because how much may go on the truck and who
 * may change it are its answers, not the register's.
 */
export function EditTruck({
    orderId,
    truckId,
    number,
    onClose,
}: {
    orderId: number;
    truckId: number;
    number: number;
    onClose: () => void;
}) {
    const detail = useQuery({
        queryKey: orderKeys.one(orderId),
        queryFn: () => ordersApi.get(orderId),
    });
    const order = detail.data;
    const truck = order?.trucks?.find((one) => one.id === truckId);
    const refusal =
        order === undefined
            ? null
            : order.status === 'cancelled'
              ? 'Замовлення скасовано, його відправки не змінюються.'
              : truck === undefined || truck.voided
                ? 'Цю відправку вже скасовано, змінювати в ній нічого.'
                : order.acts.may_void === true
                  ? null
                  : 'Відправку змінює той, хто має право відправляти замовлення.';
    return (
        <Modal
            isOpen
            size="lg"
            onClose={onClose}
            title={`Змінити відправку № ${number}`}
            description={
                order && truck
                    ? `Замовлення ${orderTitle(order)}, ${order.customer}. Відправлено ${whenWho(truck.sent_at, truck.sent_by_name)}.`
                    : undefined
            }
        >
            {refusal !== null ? (
                <p className="m-0 text-sm text-ink">{refusal}</p>
            ) : order && truck ? (
                // An article leads nowhere from here: a press would throw the counts away.
                <OpenBatteryContext value={null}>
                    <EditTruckForm key={truck.id} order={order} truck={truck} onClose={onClose} />
                </OpenBatteryContext>
            ) : detail.isError ? (
                <LoadFailed
                    text={`Відправка не завантажилась: ${stationErrorText(detail.error)}`}
                    onRetry={() => void detail.refetch()}
                    busy={detail.isFetching}
                />
            ) : (
                <Skeleton lines={4} className="h-[200px]" />
            )}
        </Modal>
    );
}
