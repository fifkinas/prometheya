import { useId, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft } from 'lucide-react';

import {
    FILE_TOO_LARGE,
    ORDER_FILE_MAX_BYTES,
    ordersApi,
    PAPER_TOO_LARGE,
    type OrderDetail,
    type OrderFile,
    type OrderFileKind,
    type OrderItem,
    type OrderShipment,
    type OrderTruck,
    readiness,
} from '@/api/orders.api';
import { orderKeys } from '@/api/queryKeys';
import {
    Badge,
    Button,
    Card,
    CardHeader,
    DateField,
    Input,
    Select,
    Skeleton,
    useConfirm,
} from '@/components/ui';
import { STAGE_LOOK, type BarStage } from '@/features/production/stageColors';
import { unitStageLabel } from '@/features/production/stageLabels';
import { stationErrorText } from '@/features/stations/stationErrors';
import { formatFullDate, todayKyivISO } from '@/lib/date';

import { kyivDayClock } from '../production/kyivClock';
import ProductivityTable from '../production/ProductivityTable';
import { amount } from './amount';
import { OrderNo } from './OrderNo';
import { OrderActs } from './OrderActs';
import { EtaBlock, OrderProgress } from './OrderProgress';
import OrderStockLines from './OrderStockLines';
import { ArticleName } from './ArticleName';
import { archivedWords, cancelledWhy } from './lists/closedWords';
import { EditTruck } from './shipments/EditTruck';
import { refreshAfterOrderMove } from './orderMoves';
import { itemPacked, itemPassed, itemStages } from './stageBar';
import {
    FILE_KIND_WORDS,
    FLOW_STAGES,
    SPOILED_STAGES,
    STATUS_TONES,
    STATUS_WORDS,
    fileSize,
    isOverdue,
    pieces,
} from './words';

/** One numeric column of the items table: its word and what a row puts in it. */
interface ItemColumn {
    key: string;
    header: string;
    cell: (item: OrderItem) => number;
}

/**
 * The stage columns of the items table («ЗВ-2b»): what each article has
 * PASSED, as the bar's rows count it, under the bar's words.
 *
 * «Надруковано» is every labelled pack, uncapped — the head of the funnel and
 * the one place an over-print shows; then one column per ticked stage, capped
 * like the bar (`passedByStage`, the helper the bar's rows read); then
 * «Упаковано» once a pack is packed and packing is not already a ticked
 * column («ЗВ-3»), capped at done as the bar's own packing row is. An older
 * item without `bar` reads `item.passed`. Null when an item carries neither —
 * the table then keeps the occupancy columns.
 */
function passedColumns(order: OrderDetail): ItemColumn[] | null {
    if (!order.items.every((item) => item.bar || item.passed)) return null;
    const route = order.route_stages;
    // The same three helpers the board «В роботі» reads («ЗВ-2»): one number per word.
    const stages = itemStages(order.items, route);
    const packedOf = (item: OrderItem) => itemPacked(item);
    const passedOf = (item: OrderItem, stage: BarStage): number => itemPassed(item, stage, route);
    const columns: ItemColumn[] = [
        {
            key: 'printed',
            header: unitStageLabel('printed'),
            cell: (item) => Object.values(item.counts).reduce((sum, n) => sum + n, 0),
        },
        ...stages.map((stage) => ({
            key: stage,
            header: STAGE_LOOK[stage].word,
            cell: (item: OrderItem) => passedOf(item, stage),
        })),
    ];
    if (!stages.includes('packed') && order.items.some((item) => packedOf(item) > 0)) {
        columns.push({ key: 'packed', header: STAGE_LOOK.packed.word, cell: packedOf });
    }
    return columns;
}

/** Today's columns for an item with neither `bar` nor `passed`: where packs stand now. */
function occupancyColumns(order: OrderDetail): ItemColumn[] {
    const packed = order.items.some((item) => (item.counts.packed ?? 0) > 0) ? ['packed'] : [];
    return [...FLOW_STAGES, ...packed].map((stage) => ({
        key: stage,
        header: unitStageLabel(stage),
        cell: (item) => item.counts[stage] ?? 0,
    }));
}

/**
 * The items with a count per stage — what each article has passed («ЗВ-2b»),
 * «Відправлено» once a truck has left («ЗВ-1»), and the
 * spoiled end states only when one is not zero.
 */
function ItemsTable({ order }: { order: OrderDetail }) {
    const passed = passedColumns(order);
    const spoiled = SPOILED_STAGES.filter((stage) =>
        order.items.some((item) => (item.counts[stage] ?? 0) > 0),
    ).map((stage): ItemColumn => ({
        key: stage,
        header: unitStageLabel(stage),
        cell: (item) => item.counts[stage] ?? 0,
    }));
    // Packs that passed the truck. What is still owed is no stage passed, so it
    // stays in the «Відправки» subtitle and never becomes a column here.
    const sent: ItemColumn[] = order.items.some((item) => (item.shipped ?? 0) > 0)
        ? [{ key: 'shipped', header: 'Відправлено', cell: (item) => item.shipped ?? 0 }]
        : [];
    const columns = [...(passed ?? occupancyColumns(order)), ...sent, ...spoiled];
    // «ЗВ-2a»: the thin bar on every article line, when the server sends one
    // and the order is not cancelled (a cancelled order draws no bar).
    const staged = order.status !== 'cancelled' && order.items.some((item) => item.bar);
    // The foot sums the very numbers the cells show.
    const total = (column: ItemColumn) =>
        order.items.reduce((sum, item) => sum + column.cell(item), 0);
    return (
        <div className="flex flex-col gap-2">
            <div className="overflow-x-auto">
                <table className="w-full border-collapse text-sm tabular-nums">
                    <thead>
                        <tr className="border-b border-line text-left text-ink-muted">
                            <th scope="col" className="py-2 pr-4 font-semibold">
                                Виріб
                            </th>
                            <th scope="col" className="px-2 py-2 text-right font-semibold">
                                Замовлено
                            </th>
                            {staged && (
                                <th scope="col" className="px-2 py-2 font-semibold">
                                    Виконано
                                </th>
                            )}
                            {columns.map((column) => (
                                <th
                                    key={column.key}
                                    scope="col"
                                    className="px-2 py-2 text-right font-semibold"
                                >
                                    {column.header}
                                </th>
                            ))}
                        </tr>
                    </thead>
                    <tbody>
                        {order.items.map((item) => (
                            <tr key={item.battery_id} className="border-b border-line">
                                <th scope="row" className="py-2 pr-4 text-left font-normal">
                                    <ArticleName
                                        batteryId={item.battery_id}
                                        article={item.article}
                                    />
                                    {item.display_name && (
                                        <span className="block text-ink-muted">
                                            {item.display_name}
                                        </span>
                                    )}
                                </th>
                                <td className="px-2 py-2 text-right font-semibold text-ink">
                                    {pieces(item.quantity)}
                                </td>
                                {staged && (
                                    <td className="px-2 py-2">
                                        <OrderProgress
                                            variant="thin"
                                            percent={item.percent}
                                            ready={item.ready}
                                            total={item.quantity}
                                            bar={item.bar}
                                        />
                                    </td>
                                )}
                                {columns.map((column) => (
                                    <td key={column.key} className="px-2 py-2 text-right text-ink">
                                        {pieces(column.cell(item))}
                                    </td>
                                ))}
                            </tr>
                        ))}
                    </tbody>
                    {order.items.length > 1 && (
                        <tfoot>
                            <tr className="text-ink">
                                <th scope="row" className="py-2 pr-4 text-left font-semibold">
                                    Разом
                                </th>
                                <td className="px-2 py-2 text-right font-semibold">
                                    {pieces(order.total)}
                                </td>
                                {staged && (
                                    <td className="px-2 py-2">
                                        <OrderProgress
                                            variant="thin"
                                            percent={order.percent}
                                            ready={order.ready}
                                            total={order.total}
                                            bar={order.bar}
                                        />
                                    </td>
                                )}
                                {columns.map((column) => (
                                    <td
                                        key={column.key}
                                        className="px-2 py-2 text-right font-semibold"
                                    >
                                        {pieces(total(column))}
                                    </td>
                                ))}
                            </tr>
                        </tfoot>
                    )}
                </table>
            </div>
            {passed && (
                <p className="m-0 text-sm text-ink-muted">
                    Кожна колонка — скільки пакетів пройшло цей етап. Де пакети зараз — на смузі
                    вище.
                </p>
            )}
        </div>
    );
}

function Revisions({ order }: { order: OrderDetail }) {
    return (
        <ul className="m-0 list-none divide-y divide-line p-0">
            {order.revisions.map((rev) => (
                <li key={rev.revision} className="flex flex-col gap-1 py-3">
                    <span className="text-sm font-semibold text-ink">
                        {rev.revision === 0 ? 'Розміщено' : `Зміна ${rev.revision}`} ·{' '}
                        {rev.changed_by_name} · {kyivDayClock(rev.changed_at)}
                    </span>
                    {rev.lines.length > 0 && (
                        <ul className="m-0 list-disc pl-5 text-sm text-ink">
                            {rev.lines.map((line) => (
                                <li key={line}>{line}</li>
                            ))}
                        </ul>
                    )}
                    {rev.note && (
                        <span className="text-sm text-ink-muted">Пояснення: {rev.note}</span>
                    )}
                </li>
            ))}
        </ul>
    );
}

function Files({ order }: { order: OrderDetail }) {
    const queryClient = useQueryClient();
    const confirm = useConfirm();
    const fileId = useId();
    const fileInput = useRef<HTMLInputElement>(null);
    const [kind, setKind] = useState<OrderFileKind>('invoice');
    const [error, setError] = useState<string | null>(null);

    const refresh = () => void queryClient.invalidateQueries({ queryKey: orderKeys.all });

    const attach = useMutation({
        mutationFn: (file: File) => ordersApi.attach(order.id, file, kind),
        onSuccess: refresh,
        onError: (e) => setError(stationErrorText(e)),
    });
    const remove = useMutation({
        mutationFn: (file: OrderFile) => ordersApi.removeFile(order.id, file.id),
        onSuccess: refresh,
        onError: (e) => setError(stationErrorText(e)),
    });
    const download = useMutation({
        mutationFn: (file: OrderFile) => ordersApi.download(order.id, file),
        onError: (e) => setError(stationErrorText(e)),
    });

    const pick = (picked: FileList | null) => {
        setError(null);
        const file = picked?.[0];
        if (fileInput.current) fileInput.current.value = '';
        if (!file) return;
        if (file.size > ORDER_FILE_MAX_BYTES) {
            setError(`${file.name}: ${PAPER_TOO_LARGE}`);
            return;
        }
        attach.mutate(file);
    };

    const askRemove = async (file: OrderFile) => {
        setError(null);
        const yes = await confirm({
            title: `Видалити файл «${file.filename}»?`,
            message:
                'Файл зникне із замовлення для всіх. Повернути його можна, лише прикріпивши знову.',
            confirmLabel: 'Видалити файл',
            danger: true,
        });
        if (yes) remove.mutate(file);
    };

    const mayDelete = order.status === 'placed';
    const mayAttach = order.status !== 'cancelled';

    return (
        <div className="flex flex-col gap-3">
            {order.files.length === 0 ? (
                <p className="m-0 text-sm text-ink-muted">Файлів не прикріплено.</p>
            ) : (
                <ul className="m-0 list-none divide-y divide-line p-0">
                    {order.files.map((file) => (
                        <li
                            key={file.id}
                            className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2"
                        >
                            <Badge tone={file.kind === 'invoice' ? 'info' : 'neutral'} size="sm">
                                {FILE_KIND_WORDS[file.kind]}
                            </Badge>
                            <span className="min-w-0 flex-1 basis-48 truncate text-sm text-ink">
                                {file.filename}
                            </span>
                            <span className="text-xs text-ink-subtle">
                                {fileSize(file.size_bytes)} · {file.uploaded_by_name} ·{' '}
                                {kyivDayClock(file.uploaded_at)}
                            </span>
                            <Button
                                size="sm"
                                variant="outline"
                                onClick={() => download.mutate(file)}
                                aria-label={`Завантажити ${file.filename}`}
                            >
                                Завантажити
                            </Button>
                            {mayDelete && (
                                <Button
                                    size="sm"
                                    variant="ghost"
                                    onClick={() => void askRemove(file)}
                                    aria-label={`Видалити ${file.filename}`}
                                >
                                    Видалити
                                </Button>
                            )}
                        </li>
                    ))}
                </ul>
            )}
            {mayAttach && (
                <div className="flex flex-wrap items-end gap-3">
                    <div className="w-56">
                        <Select
                            label="Що це за файл"
                            selectSize="sm"
                            value={kind}
                            onChange={(e) => setKind(e.target.value as OrderFileKind)}
                            options={[
                                { value: 'invoice', label: 'Накладна' },
                                { value: 'other', label: 'Інший документ' },
                            ]}
                        />
                    </div>
                    <input
                        ref={fileInput}
                        id={fileId}
                        type="file"
                        aria-label="Файл до замовлення"
                        className="sr-only"
                        accept=".pdf,.png,.jpg,.jpeg,.xlsx,.docx"
                        onChange={(e) => pick(e.target.files)}
                    />
                    <Button
                        size="sm"
                        variant="outline"
                        isLoading={attach.isPending}
                        onClick={() => fileInput.current?.click()}
                    >
                        Прикріпити файл
                    </Button>
                </div>
            )}
            {error && (
                <p role="alert" className="m-0 text-sm font-semibold text-danger">
                    {error}
                </p>
            )}
        </div>
    );
}

/** «Довеземо до 15.10.2026: стрічку везе пошта» — the placer's word on the missing parts. */
function shortageWords(order: OrderDetail): string | null {
    const { shortage_note: note, shortage_eta: eta } = order;
    if (!note && !eta) return null;
    const when = eta ? `Довеземо до ${formatFullDate(eta)}` : 'Довеземо';
    return note ? `${when}: ${note}` : when;
}

/**
 * «Довеземо до» — written inline by whoever may correct the order, read by
 * everybody. Offered while the order is short or already carries a word; a
 * green order with nothing said needs no field.
 */
function Shortage({ order }: { order: OrderDetail }) {
    const queryClient = useQueryClient();
    const [editing, setEditing] = useState(false);
    const [note, setNote] = useState(order.shortage_note ?? '');
    const [eta, setEta] = useState(order.shortage_eta ?? '');
    const [error, setError] = useState<string | null>(null);

    const save = useMutation({
        mutationFn: (body: { note: string | null; eta: string | null }) =>
            ordersApi.setShortage(order.id, body),
        onSuccess: (detail) => {
            queryClient.setQueryData(orderKeys.one(detail.id), detail);
            void queryClient.invalidateQueries({ queryKey: orderKeys.all });
            setEditing(false);
        },
        onError: (e) => setError(stationErrorText(e)),
    });

    const words = shortageWords(order);
    const mayEdit = order.acts.may_edit;
    if (!words && !(mayEdit && order.stock?.status === 'short')) return null;

    const open = () => {
        setError(null);
        setNote(order.shortage_note ?? '');
        setEta(order.shortage_eta ?? '');
        setEditing(true);
    };

    if (!editing) {
        return (
            <div className="flex flex-wrap items-center gap-3">
                <p className={`m-0 text-sm ${words ? 'font-semibold text-ink' : 'text-ink-muted'}`}>
                    {words ?? 'Коли довезуть комплектуючі, яких не вистачає, ще не сказано.'}
                </p>
                {mayEdit && (
                    <Button size="sm" variant="outline" onClick={open}>
                        {words ? 'Змінити' : 'Вказати, коли довеземо'}
                    </Button>
                )}
            </div>
        );
    }

    return (
        <form
            className="flex flex-col gap-3"
            onSubmit={(event) => {
                event.preventDefault();
                setError(null);
                save.mutate({ note: note.trim() || null, eta: eta || null });
            }}
        >
            <div className="flex flex-wrap items-end gap-3">
                <div className="w-48">
                    <DateField
                        label="Довеземо до"
                        inputSize="sm"
                        value={eta}
                        onChange={(iso) => setEta(iso ?? '')}
                    />
                </div>
                <div className="min-w-0 flex-1 basis-64">
                    <Input
                        label="Що і як довеземо"
                        inputSize="sm"
                        value={note}
                        onChange={(e) => setNote(e.target.value)}
                        hint="Прочитають завод і склад. До 300 символів."
                    />
                </div>
            </div>
            <div className="flex flex-wrap gap-3">
                <Button type="submit" size="sm" variant="success" isLoading={save.isPending}>
                    Зберегти
                </Button>
                {words && (
                    <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        disabled={save.isPending}
                        onClick={() => {
                            setError(null);
                            save.mutate({ note: null, eta: null });
                        }}
                    >
                        Прибрати
                    </Button>
                )}
                <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    disabled={save.isPending}
                    onClick={() => setEditing(false)}
                >
                    Не змінювати
                </Button>
            </div>
            {error && (
                <p role="alert" className="m-0 text-sm font-semibold text-danger">
                    {error}
                </p>
            )}
        </form>
    );
}

/** What the warehouse booked «до замовлення», newest first as the server sends it. */
function Arrivals({ order }: { order: OrderDetail }) {
    if (order.arrivals.length === 0) return null;
    return (
        <section aria-label="Надійшло для цього замовлення" className="flex flex-col gap-2">
            <h4 className="m-0 text-base font-semibold text-ink">Надійшло для цього замовлення</h4>
            <ul className="m-0 list-none divide-y divide-line p-0">
                {order.arrivals.map((arrival) => (
                    <li
                        key={arrival.id}
                        className="flex flex-wrap items-baseline gap-x-3 gap-y-1 py-2 text-sm"
                    >
                        <span className="font-semibold text-ink tabular-nums">
                            {amount(arrival.amount, arrival.unit)}
                        </span>
                        <span className="text-ink">{arrival.material}</span>
                        <span className="text-xs text-ink-subtle">{kyivDayClock(arrival.at)}</span>
                        {arrival.comment && (
                            <span className="basis-full text-ink-muted">{arrival.comment}</span>
                        )}
                    </li>
                ))}
            </ul>
        </section>
    );
}

/**
 * «Склад» on the order page («У-6»): the live answer while the order is in
 * work, the placer's «Довеземо до», and the deliveries booked for it. A
 * shipped or cancelled order keeps only what arrived.
 */
function StockCard({ order }: { order: OrderDetail }) {
    if (order.stock === null && order.arrivals.length === 0) return null;
    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title="Склад"
                subtitle="Комплектуючі на це замовлення — за карткою кожного виробу (Батареї → картка → Комплектуючі)."
            />
            <div className="flex flex-col gap-5">
                {order.stock && <OrderStockLines answer={order.stock} withWrittenOff />}
                {order.status === 'placed' && <Shortage order={order} />}
                <Arrivals order={order} />
            </div>
        </Card>
    );
}

/** The server's ceiling on a truck's waybill scans («ЗВ-6», `TRUCK_FILES_MAX`). */
const TRUCK_FILES_MAX = 3;

/** «причина.» — the refusal's own closing stop dropped, so the sentence ends once. */
const clause = (text: string) => text.replace(/[.\s]+$/, '');

/** A file picked for a waybill: refused here when over 10 MB, so a truck never waits on it. */
function tooBig(file: File): string | null {
    return file.size > ORDER_FILE_MAX_BYTES ? `${file.name}: ${FILE_TOO_LARGE}` : null;
}

/**
 * One scan of a truck's waybill («ЗВ-16»). «Прибрати» takes its reason in
 * place; the file is never deleted: it stays listed, struck through, with
 * who took it off and why, and still opens.
 */
function WaybillFileLine({
    order,
    truck,
    file,
    onError,
}: {
    order: OrderDetail;
    truck: OrderTruck;
    file: OrderFile;
    onError: (text: string | null) => void;
}) {
    const queryClient = useQueryClient();
    const [taking, setTaking] = useState(false);
    const [reason, setReason] = useState('');
    const takeOff = useMutation({
        mutationFn: () => ordersApi.voidWaybill(order.id, truck.id, file.id, reason.trim()),
        onSuccess: () => {
            void queryClient.invalidateQueries({ queryKey: orderKeys.all });
            setTaking(false);
            setReason('');
        },
        onError: (e) => onError(stationErrorText(e)),
    });
    const download = useMutation({
        mutationFn: () => ordersApi.downloadWaybill(order.id, truck.id, file),
        onError: (e) => onError(stationErrorText(e)),
    });
    const off = Boolean(file.voided_at);
    return (
        <li className="flex flex-col gap-2 py-1">
            <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <span
                    className={`min-w-0 flex-1 basis-48 truncate text-sm ${
                        off ? 'text-ink-muted line-through' : 'text-ink'
                    }`}
                >
                    {file.filename}
                </span>
                <span className="text-xs text-ink-subtle">
                    {fileSize(file.size_bytes)} · {file.uploaded_by_name} ·{' '}
                    {kyivDayClock(file.uploaded_at)}
                </span>
                <Button
                    size="sm"
                    variant="outline"
                    onClick={() => download.mutate()}
                    aria-label={`Завантажити ${file.filename}`}
                >
                    Завантажити
                </Button>
                {!off && order.acts.may_delete_waybill_file && !taking && (
                    <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => {
                            onError(null);
                            setReason('');
                            setTaking(true);
                        }}
                        aria-label={`Прибрати файл ${file.filename}`}
                    >
                        Прибрати
                    </Button>
                )}
            </span>
            {off && (
                <span className="text-xs text-ink-muted">
                    Прибрано {kyivDayClock(file.voided_at ?? null)} ·{' '}
                    {file.voided_by_name || 'не записано'}: {file.void_reason}
                </span>
            )}
            {taking && (
                <div className="flex flex-wrap items-end gap-3">
                    <div className="min-w-0 flex-1 basis-64">
                        <Input
                            label={`Чому прибираєте «${file.filename}»`}
                            inputSize="sm"
                            maxLength={300}
                            value={reason}
                            onChange={(e) => setReason(e.target.value)}
                            hint="Файл лишиться в списку закресленим. Причину прочитають у журналі."
                        />
                    </div>
                    <Button
                        size="sm"
                        variant="danger"
                        disabled={reason.trim() === ''}
                        isLoading={takeOff.isPending}
                        onClick={() => {
                            onError(null);
                            takeOff.mutate();
                        }}
                    >
                        Прибрати файл
                    </Button>
                    <Button
                        size="sm"
                        variant="ghost"
                        disabled={takeOff.isPending}
                        onClick={() => setTaking(false)}
                    >
                        Не прибирати
                    </Button>
                </div>
            )}
        </li>
    );
}

/**
 * The next truck («ЗВ-1»): a row per article with what is on the shelf, the
 * field prefilled with what may leave now and capped at it, a note, and
 * («ЗВ-6») the waybill's number and file, both optional. A refusal keeps the
 * form as typed and says the server's sentence under it; only a sent truck
 * closes it. The file follows to the truck the answer names: a refused file
 * never un-sends the truck — `onSent` carries the sentence that says both.
 */
function ShipmentForm({
    order,
    onClose,
    onSent,
}: {
    order: OrderDetail;
    onClose: () => void;
    onSent: (truckId: number, fileRefusal: string | null) => void;
}) {
    const queryClient = useQueryClient();
    const fileId = useId();
    const fileHintId = useId();
    const fileInput = useRef<HTMLInputElement>(null);
    const lines = order.items.flatMap((item) =>
        item.item_id === undefined
            ? []
            : [{ item, id: item.item_id, cap: Math.max(0, item.sendable ?? 0) }],
    );
    const [counts, setCounts] = useState<Record<number, string>>(() =>
        Object.fromEntries(lines.map((line) => [line.id, String(line.cap)])),
    );
    const [note, setNote] = useState('');
    const [waybill, setWaybill] = useState('');
    const [file, setFile] = useState<File | null>(null);
    const [error, setError] = useState<string | null>(null);

    const countOf = (id: number): number => {
        const n = Math.floor(Number(counts[id] ?? ''));
        return Number.isFinite(n) ? n : 0;
    };
    const chosen = lines
        .map((line) => ({ item_id: line.id, quantity: countOf(line.id) }))
        .filter((line) => line.quantity > 0);

    const send = useMutation({
        mutationFn: async () => {
            const sent = await ordersApi.sendShipment(order.id, {
                lines: chosen,
                note: note.trim() || null,
                waybill_number: waybill.trim() || null,
            });
            let fileRefusal: string | null = null;
            if (file) {
                try {
                    await ordersApi.attachWaybill(order.id, sent.truck.id, file);
                } catch (e) {
                    fileRefusal = `Відправку № ${sent.truck.number} записано. Файл ТТН не додано: ${clause(stationErrorText(e))}.`;
                }
            }
            return { ...sent, fileRefusal };
        },
        onSuccess: ({ order: detail, truck, fileRefusal }) => {
            queryClient.setQueryData(orderKeys.one(detail.id), detail);
            refreshAfterOrderMove(queryClient);
            onSent(truck.id, fileRefusal);
            onClose();
        },
        onError: (e) => setError(stationErrorText(e)),
    });

    const change = (id: number, cap: number, raw: string) => {
        if (raw === '') {
            setCounts((now) => ({ ...now, [id]: '' }));
            return;
        }
        const n = Math.floor(Number(raw));
        if (!Number.isFinite(n)) return;
        setCounts((now) => ({ ...now, [id]: String(Math.min(cap, Math.max(0, n))) }));
    };

    const pick = (picked: FileList | null) => {
        setError(null);
        const chosenFile = picked?.[0];
        if (fileInput.current) fileInput.current.value = '';
        if (!chosenFile) return;
        const refusal = tooBig(chosenFile);
        if (refusal) {
            setError(refusal);
            return;
        }
        setFile(chosenFile);
    };

    return (
        <form
            aria-label="Нова відправка"
            className="flex flex-col gap-3"
            onSubmit={(event) => {
                event.preventDefault();
                setError(null);
                send.mutate();
            }}
        >
            <ul className="m-0 list-none divide-y divide-line p-0">
                {lines.map(({ item, id, cap }) => {
                    const onShelf = item.on_shelf ?? 0;
                    const remaining = item.remaining ?? 0;
                    return (
                        <li key={id} className="flex flex-wrap items-center gap-x-4 gap-y-2 py-2">
                            <span className="min-w-0 flex-1 basis-48">
                                <span className="block font-mono font-semibold text-ink">
                                    {item.article}
                                </span>
                                <span className="block text-sm text-ink-muted tnum">
                                    {remaining === 0
                                        ? 'відправлено все замовлене'
                                        : `на полиці ${pieces(onShelf)}${
                                              remaining < onShelf
                                                  ? ` · залишилось відправити ${pieces(remaining)}`
                                                  : ''
                                          }`}
                                </span>
                            </span>
                            <div className="w-32">
                                <Input
                                    type="number"
                                    inputMode="numeric"
                                    inputSize="sm"
                                    min={0}
                                    max={cap}
                                    step={1}
                                    aria-label={`${item.article}: скільки відправляємо`}
                                    disabled={cap === 0}
                                    value={counts[id] ?? ''}
                                    onChange={(e) => change(id, cap, e.target.value)}
                                />
                            </div>
                        </li>
                    );
                })}
            </ul>
            <Input
                label="Примітка до відправки"
                inputSize="sm"
                maxLength={300}
                value={note}
                onChange={(e) => setNote(e.target.value)}
                hint="Номер машини, водій. До 300 символів"
            />
            <div className="grid gap-3 sm:grid-cols-2">
                <Input
                    label="Номер ТТН"
                    inputSize="sm"
                    maxLength={40}
                    value={waybill}
                    onChange={(e) => setWaybill(e.target.value)}
                    hint="Необов'язково. До 40 символів"
                />
                <div className="flex min-w-0 flex-col gap-2">
                    <label htmlFor={fileId} className="pl-2 overline">
                        Файл ТТН
                    </label>
                    <input
                        ref={fileInput}
                        id={fileId}
                        type="file"
                        className="sr-only"
                        accept=".pdf,.png,.jpg,.jpeg"
                        aria-describedby={fileHintId}
                        onChange={(e) => pick(e.target.files)}
                    />
                    <div className="flex min-w-0 flex-wrap items-center gap-2">
                        <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            onClick={() => fileInput.current?.click()}
                        >
                            {file ? 'Вибрати інший файл' : 'Вибрати файл'}
                        </Button>
                        {file && (
                            <>
                                <span className="min-w-0 truncate text-sm text-ink">
                                    {file.name} · {fileSize(file.size)}
                                </span>
                                <Button
                                    type="button"
                                    size="sm"
                                    variant="ghost"
                                    onClick={() => setFile(null)}
                                >
                                    Прибрати файл
                                </Button>
                            </>
                        )}
                    </div>
                    <p id={fileHintId} className="m-0 pl-2 text-xs text-ink-subtle">
                        PDF або фото, до 10 МБ
                    </p>
                </div>
            </div>
            <div className="flex flex-wrap items-center gap-3">
                <Button
                    type="submit"
                    size="sm"
                    variant="success"
                    disabled={chosen.length === 0}
                    isLoading={send.isPending}
                >
                    Відправити
                </Button>
                <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    disabled={send.isPending}
                    onClick={onClose}
                >
                    Не відправляти
                </Button>
                {chosen.length === 0 && (
                    <span className="text-sm text-ink-muted">
                        Вкажіть кількість хоча б для одного виробу.
                    </span>
                )}
            </div>
            {error && (
                <p role="alert" className="m-0 text-sm font-semibold text-danger">
                    {error}
                </p>
            )}
        </form>
    );
}

/**
 * One article row that left on a truck. A voided row stays, struck through,
 * with who voided it and why; «Скасувати» takes its reason in place and asks
 * with it before the void. Inside a truck the time, the sender and the note
 * are the truck's head; an older server's flat list says them on every row.
 */
function ShipmentRow({
    order,
    row,
    inTruck,
}: {
    order: OrderDetail;
    row: OrderShipment;
    inTruck: boolean;
}) {
    const queryClient = useQueryClient();
    const confirm = useConfirm();
    const [voiding, setVoiding] = useState(false);
    const [reason, setReason] = useState('');
    const [error, setError] = useState<string | null>(null);

    const voidRow = useMutation({
        mutationFn: () => ordersApi.voidShipment(order.id, row.id, reason.trim()),
        onSuccess: (detail) => {
            queryClient.setQueryData(orderKeys.one(detail.id), detail);
            refreshAfterOrderMove(queryClient);
            setVoiding(false);
            setReason('');
        },
        onError: (e) => setError(stationErrorText(e)),
    });

    const askVoid = async () => {
        setError(null);
        const yes = await confirm({
            title: `Скасувати відправку ${row.article} × ${pieces(row.quantity)}?`,
            message: `Причина: ${reason.trim()}. Ці пакети знову рахуватимуться на полиці; рядок лишиться в списку закресленим.`,
            confirmLabel: 'Скасувати відправку',
            danger: true,
        });
        if (yes) voidRow.mutate();
    };

    const voided = row.voided_at !== null;
    return (
        <li className="flex flex-col gap-2 py-2">
            <span className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
                <span className={`tnum ${voided ? 'text-ink-muted line-through' : 'text-ink'}`}>
                    {!inTruck && (
                        <>
                            {kyivDayClock(row.shipped_at)} · {row.shipped_by_name || '—'} ·{' '}
                        </>
                    )}
                    <span className="font-mono font-semibold">{row.article}</span> ×{' '}
                    {pieces(row.quantity)}
                    {!inTruck && row.note ? ` · ${row.note}` : ''}
                </span>
                {!voided && order.acts.may_void && !voiding && (
                    <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => {
                            setError(null);
                            setReason('');
                            setVoiding(true);
                        }}
                    >
                        Скасувати
                    </Button>
                )}
            </span>
            {voided && (
                <span className="text-sm text-ink-muted">
                    Скасовано {kyivDayClock(row.voided_at)} · {row.voided_by_name ?? '—'}:{' '}
                    {row.void_reason}
                </span>
            )}
            {voiding && (
                <div className="flex flex-wrap items-end gap-3">
                    <div className="min-w-0 flex-1 basis-64">
                        <Input
                            label="Причина скасування відправки"
                            inputSize="sm"
                            maxLength={300}
                            value={reason}
                            onChange={(e) => setReason(e.target.value)}
                            hint="Обов'язково. Її прочитають у журналі."
                        />
                    </div>
                    <Button
                        size="sm"
                        variant="danger"
                        disabled={reason.trim() === ''}
                        isLoading={voidRow.isPending}
                        onClick={() => void askVoid()}
                    >
                        Скасувати відправку
                    </Button>
                    <Button
                        size="sm"
                        variant="ghost"
                        disabled={voidRow.isPending}
                        onClick={() => setVoiding(false)}
                    >
                        Не скасовувати
                    </Button>
                </div>
            )}
            {error && (
                <p role="alert" className="m-0 text-sm font-semibold text-danger">
                    {error}
                </p>
            )}
        </li>
    );
}

/**
 * One truck («ЗВ-6», P-183 T6): «Відправка № k · дата, час · хто», its
 * article rows, the note, then its waybill — the number with the scans by
 * name, or «ТТН не додано» while it owes both. The holders of either right
 * (`acts.may_waybill`) add or change the number and add a scan; a scan is
 * taken off with its reason only while the order is in work, and stays
 * listed, struck through («ЗВ-16»). A truck whose every row is voided
 * reads «Відправку № k скасовано» and keeps its waybill. `notice` is the send
 * form's sentence about a file the server refused — said here, beside the
 * button that offers the file again.
 */
function TruckBlock({
    order,
    truck,
    notice,
    onFiled,
}: {
    order: OrderDetail;
    truck: OrderTruck;
    notice: string | null;
    onFiled: () => void;
}) {
    const queryClient = useQueryClient();
    const fileInput = useRef<HTMLInputElement>(null);
    const [editing, setEditing] = useState(false);
    const [number, setNumber] = useState('');
    const [error, setError] = useState<string | null>(null);
    const [correcting, setCorrecting] = useState(false);

    const { acts } = order;
    const mayWaybill = acts.may_waybill ?? false;
    // «ЗВ-16»: a scan taken off is still listed, but it is no paper.
    const live = truck.files.filter((file) => !file.voided_at);
    const owes = !truck.waybill_number && live.length === 0;
    const title = truck.voided
        ? `Відправку № ${truck.number} скасовано`
        : `Відправка № ${truck.number}`;

    const saveNumber = useMutation({
        mutationFn: () => ordersApi.setWaybill(order.id, truck.id, number.trim() || null),
        onSuccess: (detail) => {
            queryClient.setQueryData(orderKeys.one(detail.id), detail);
            void queryClient.invalidateQueries({ queryKey: orderKeys.all });
            setEditing(false);
            setNumber('');
        },
        onError: (e) => setError(stationErrorText(e)),
    });
    const attach = useMutation({
        mutationFn: (file: File) => ordersApi.attachWaybill(order.id, truck.id, file),
        onSuccess: () => {
            void queryClient.invalidateQueries({ queryKey: orderKeys.all });
            onFiled();
        },
        onError: (e) => setError(stationErrorText(e)),
    });
    const pick = (picked: FileList | null) => {
        setError(null);
        const file = picked?.[0];
        if (fileInput.current) fileInput.current.value = '';
        if (!file) return;
        const refusal = tooBig(file);
        if (refusal) {
            setError(refusal);
            return;
        }
        attach.mutate(file);
    };

    const said = error ?? notice;
    return (
        <li aria-label={`Відправка № ${truck.number}`} className="flex flex-col gap-1 py-3">
            <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
                <p className="m-0 text-sm tnum">
                    <span
                        className={`font-semibold ${truck.voided ? 'text-ink-muted' : 'text-ink'}`}
                    >
                        {title}
                    </span>
                    <span className="text-ink-muted">
                        {' '}
                        · {kyivDayClock(truck.sent_at)} · {truck.sent_by_name || '—'}
                    </span>
                </p>
                {!truck.voided && acts.may_void && (
                    <Button
                        size="sm"
                        variant="secondary"
                        aria-label={`Змінити відправку № ${truck.number}`}
                        onClick={() => setCorrecting(true)}
                    >
                        Змінити
                    </Button>
                )}
            </div>
            {correcting && (
                <EditTruck
                    orderId={order.id}
                    truckId={truck.id}
                    number={truck.number}
                    onClose={() => setCorrecting(false)}
                />
            )}
            <ul className="m-0 list-none p-0">
                {truck.rows.map((row) => (
                    <ShipmentRow key={row.id} order={order} row={row} inTruck />
                ))}
            </ul>
            {truck.note && <p className="m-0 text-sm text-ink-muted">{truck.note}</p>}
            <div className="flex flex-col gap-2 pt-1">
                <p className="m-0 text-sm">
                    {truck.waybill_number ? (
                        <span className="text-ink">
                            ТТН №{' '}
                            <span className="font-mono font-semibold">{truck.waybill_number}</span>
                        </span>
                    ) : owes ? (
                        <span className={truck.voided ? 'text-ink-muted' : 'text-warning'}>
                            ТТН не додано
                        </span>
                    ) : (
                        <span className="text-ink">ТТН</span>
                    )}
                </p>
                {truck.files.length > 0 && (
                    <ul
                        aria-label={`Файли ТТН відправки № ${truck.number}`}
                        className="m-0 list-none p-0"
                    >
                        {truck.files.map((file) => (
                            <WaybillFileLine
                                key={file.id}
                                order={order}
                                truck={truck}
                                file={file}
                                onError={setError}
                            />
                        ))}
                    </ul>
                )}
                {editing ? (
                    <form
                        aria-label={`Номер ТТН відправки № ${truck.number}`}
                        className="flex flex-wrap items-end gap-3"
                        onSubmit={(event) => {
                            event.preventDefault();
                            setError(null);
                            saveNumber.mutate();
                        }}
                    >
                        <div className="min-w-0 flex-1 basis-56">
                            <Input
                                label="Номер ТТН"
                                inputSize="sm"
                                maxLength={40}
                                value={number}
                                onChange={(e) => setNumber(e.target.value)}
                                hint={
                                    truck.waybill_number
                                        ? 'До 40 символів. Порожнє поле прибирає номер'
                                        : 'До 40 символів'
                                }
                            />
                        </div>
                        <Button type="submit" size="sm" isLoading={saveNumber.isPending}>
                            Зберегти номер
                        </Button>
                        <Button
                            type="button"
                            size="sm"
                            variant="ghost"
                            disabled={saveNumber.isPending}
                            onClick={() => setEditing(false)}
                        >
                            Не змінювати
                        </Button>
                    </form>
                ) : (
                    mayWaybill && (
                        <div className="flex flex-wrap items-center gap-2">
                            {(truck.waybill_number || !truck.voided) && (
                                <Button
                                    size="sm"
                                    variant="outline"
                                    onClick={() => {
                                        setError(null);
                                        setNumber(truck.waybill_number ?? '');
                                        setEditing(true);
                                    }}
                                >
                                    {truck.waybill_number ? 'Змінити номер' : 'Додати ТТН'}
                                </Button>
                            )}
                            {!truck.voided && live.length < TRUCK_FILES_MAX && (
                                <>
                                    <input
                                        ref={fileInput}
                                        type="file"
                                        aria-label={`Файл ТТН відправки № ${truck.number}`}
                                        className="sr-only"
                                        accept=".pdf,.png,.jpg,.jpeg"
                                        onChange={(e) => pick(e.target.files)}
                                    />
                                    <Button
                                        size="sm"
                                        variant="outline"
                                        isLoading={attach.isPending}
                                        onClick={() => fileInput.current?.click()}
                                    >
                                        Додати файл
                                    </Button>
                                </>
                            )}
                        </div>
                    )
                )}
                {said && (
                    <p role="alert" className="m-0 text-sm font-semibold text-danger">
                        {said}
                    </p>
                )}
            </div>
        </li>
    );
}

/**
 * «Відправки» («ЗВ-1»): every truck, newest first, and the form for the next.
 * The form and «Скасувати» are the plant's acts (`APPROVE_ORDERS`, the
 * server's `acts`); everyone else, the partner included, reads the rows.
 * «ЗВ-6»: drawn by truck, each with its waybill, and the head line counts the
 * trucks still owing it; an older server without `trucks` keeps the flat list.
 */
function Shipments({ order }: { order: OrderDetail }) {
    const [sending, setSending] = useState(false);
    const [notice, setNotice] = useState<{ truckId: number; text: string } | null>(null);

    const { acts } = order;
    const rows = order.shipments;
    // An older server sends no shipments: the old «Відвантажено» stands in «Acts».
    if (rows === undefined) return null;
    if (rows.length === 0 && !acts.may_send && !acts.send_refusal) return null;

    const trucks = order.trucks;
    const owing = order.without_waybill ?? 0;
    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title="Відправки"
                subtitle={`Відправлено ${pieces(order.shipped ?? 0)} з ${pieces(order.total)} · залишилось ${pieces(order.remaining ?? 0)}${owing > 0 ? ` · без ТТН: ${owing}` : ''}`}
            />
            <div className="flex flex-col gap-4">
                {sending ? (
                    <ShipmentForm
                        order={order}
                        onClose={() => setSending(false)}
                        onSent={(truckId, fileRefusal) =>
                            setNotice(fileRefusal ? { truckId, text: fileRefusal } : null)
                        }
                    />
                ) : (
                    (acts.may_send || acts.send_refusal) && (
                        <div className="flex flex-wrap items-center gap-3">
                            {acts.may_send && (
                                <Button
                                    variant="success"
                                    onClick={() => {
                                        setNotice(null);
                                        setSending(true);
                                    }}
                                >
                                    Нова відправка
                                </Button>
                            )}
                            {acts.send_refusal && (
                                <p className="m-0 text-sm text-ink-muted">{acts.send_refusal}</p>
                            )}
                        </div>
                    )
                )}
                {rows.length === 0 ? (
                    <p className="m-0 text-sm text-ink-muted">Відправок ще не було.</p>
                ) : trucks ? (
                    <ul aria-label="Відправки" className="m-0 list-none divide-y divide-line p-0">
                        {trucks.map((truck) => (
                            <TruckBlock
                                key={truck.id}
                                order={order}
                                truck={truck}
                                notice={notice?.truckId === truck.id ? notice.text : null}
                                onFiled={() => setNotice(null)}
                            />
                        ))}
                    </ul>
                ) : (
                    <ul aria-label="Відправки" className="m-0 list-none divide-y divide-line p-0">
                        {rows.map((row) => (
                            <ShipmentRow key={row.id} order={order} row={row} inTruck={false} />
                        ))}
                    </ul>
                )}
            </div>
        </Card>
    );
}

/**
 * One order: what is ordered, how far each article has gone, who changed what,
 * the papers, and the acts this viewer has («У-2», 02.10.2026).
 *
 * The counts are the scan log read at the moment of the request — nobody types
 * them. «Готово» is through «ВТК»; the spoiled stages stand beside the flow and
 * count toward nothing.
 */
export default function OrderPage({
    id,
    notes,
    onBack,
    onEdit,
    onRepeat,
}: {
    id: number;
    notes: string[];
    onBack: () => void;
    onEdit: () => void;
    onRepeat: (order: OrderDetail) => void;
}) {
    const detail = useQuery({
        queryKey: orderKeys.one(id),
        queryFn: () => ordersApi.get(id),
        refetchInterval: 30_000,
        refetchOnWindowFocus: true,
    });

    const back = (
        <Button variant="ghost" size="sm" onClick={onBack}>
            <ArrowLeft size={16} aria-hidden="true" />
            До списку
        </Button>
    );

    if (detail.isPending) return <Skeleton lines={5} className="h-[240px]" />;
    if (detail.isError) {
        return (
            <Card padding="lg">
                <p role="alert" className="m-0 text-sm font-semibold text-danger">
                    {stationErrorText(detail.error)}
                </p>
                <div className="mt-3">{back}</div>
            </Card>
        );
    }

    const order = detail.data;
    const overdue = isOverdue(order, todayKyivISO());
    const counted = readiness(order);
    const unsent = (order.unsent ?? []).reduce((sum, line) => sum + line.quantity, 0);
    const why = cancelledWhy(order);
    return (
        <div className="flex flex-col gap-5">
            <Card padding="lg" className="min-w-0">
                <CardHeader
                    title={
                        <span className="flex flex-wrap items-center gap-3">
                            <span>
                                Замовлення <OrderNo id={order.id} />
                            </span>
                            <Badge tone={STATUS_TONES[order.status]} size="sm">
                                {STATUS_WORDS[order.status]}
                            </Badge>
                        </span>
                    }
                    action={back}
                />
                <dl className="m-0 grid gap-x-6 gap-y-2 text-sm sm:grid-cols-[max-content_1fr]">
                    <dt className="text-ink-muted">Клієнт</dt>
                    <dd className="m-0 text-ink">{order.customer}</dd>
                    <dt className="text-ink-muted">
                        {order.items.length > 1 ? 'Вироби' : 'Виріб'}
                    </dt>
                    <dd className="m-0 flex min-w-0 flex-col gap-1">
                        {order.items.map((item) => (
                            <ArticleName
                                key={item.item_id ?? item.battery_id}
                                batteryId={item.battery_id}
                                article={item.article}
                                quantity={pieces(item.quantity)}
                            />
                        ))}
                    </dd>
                    {order.external_number && (
                        <>
                            <dt className="text-ink-muted">Номер у замовника</dt>
                            <dd className="m-0 text-ink">{order.external_number}</dd>
                        </>
                    )}
                    <dt className="text-ink-muted">Розміщено</dt>
                    <dd className="m-0 text-ink">
                        {kyivDayClock(order.placed_at)} · {order.placed_by_name}
                    </dd>
                    <dt className="text-ink-muted">Термін</dt>
                    <dd className={`m-0 ${overdue ? 'font-semibold text-danger' : 'text-ink'}`}>
                        {order.due_date
                            ? `${formatFullDate(order.due_date)}${overdue ? ' — минув' : ''}`
                            : 'не вказано'}
                    </dd>
                    {order.shipped !== undefined && (
                        <>
                            <dt className="text-ink-muted">Відправлено</dt>
                            <dd className="m-0 text-ink">
                                {pieces(order.shipped)} з {pieces(order.total)}
                                {(order.remaining ?? 0) > 0 &&
                                    `, залишилось ${pieces(order.remaining ?? 0)}`}
                            </dd>
                        </>
                    )}
                    {order.archived_at && (
                        <>
                            <dt className="text-ink-muted">Архів</dt>
                            <dd className="m-0 text-ink">{archivedWords(order)}</dd>
                        </>
                    )}
                    {order.note && (
                        <>
                            <dt className="text-ink-muted">Примітка</dt>
                            <dd className="m-0 whitespace-pre-line text-ink">{order.note}</dd>
                        </>
                    )}
                </dl>

                {order.status === 'cancelled' && (
                    <p className="mt-4 mb-0 rounded-md border border-line bg-surface-hover px-4 py-3 text-sm text-ink">
                        Скасовано {kyivDayClock(order.cancelled_at)} · {order.cancelled_by_name}
                        {why.kind && `: ${why.kind}`}
                        {why.reason && `: ${why.reason}`}
                    </p>
                )}
                {order.status === 'shipped' && (
                    <div className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-3 rounded-md border border-success/30 bg-success/10 px-4 py-3 text-sm text-ink">
                        <p className="m-0 min-w-0 flex-1 basis-64">
                            {order.closed_short ? (
                                <>
                                    <strong className="font-semibold">
                                        Закрито вручну {kyivDayClock(order.shipped_at)},{' '}
                                        {order.shipped_by_name}:
                                    </strong>{' '}
                                    {order.close_reason}.{' '}
                                    {unsent > 0 && (
                                        <strong className="font-semibold text-warning">
                                            Не відвантажено {pieces(unsent)}.
                                        </strong>
                                    )}
                                </>
                            ) : (
                                <>
                                    Відвантажено {kyivDayClock(order.shipped_at)} ·{' '}
                                    {order.shipped_by_name}
                                </>
                            )}
                            {counted.shippedStage !== null && counted.shippedStage !== 'ready' && (
                                <>
                                    <br />
                                    Відвантажено за етапом «{counted.word}».
                                </>
                            )}
                        </p>
                    </div>
                )}
                {notes.length > 0 && (
                    <div
                        role="alert"
                        className="mt-4 rounded-md border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-ink"
                    >
                        <p className="m-0 font-semibold">
                            Замовлення розміщено, але ці файли не прикріпилися — додайте їх у
                            «Файли» нижче:
                        </p>
                        <ul className="m-0 mt-1 list-disc pl-5">
                            {notes.map((note) => (
                                <li key={note}>{note}</li>
                            ))}
                        </ul>
                    </div>
                )}

                <div className="mt-5">
                    <OrderActs order={order} onEdit={onEdit} onRepeat={onRepeat} />
                </div>
            </Card>

            <Shipments order={order} />

            <Card padding="lg" className="min-w-0">
                <CardHeader
                    title="Вироби"
                    subtitle="Скільки пакетів цього замовлення на кожному етапі — за скануваннями цеху."
                />
                <div className="mb-4 flex flex-col gap-4">
                    <OrderProgress
                        variant="page"
                        cancelled={order.status === 'cancelled'}
                        percent={order.percent}
                        ready={order.ready}
                        total={order.total}
                        passed={order.passed}
                        spoiled={order.spoiled}
                        bar={order.bar}
                        stagePercent={order.stage_percent}
                        routeStages={order.route_stages}
                        unscanned={order.unscanned_words}
                        // The quarter-a-stage sentence is true of the full route only.
                        explain={counted.full}
                    />
                    {/* «ЗВ-0a», «ЗВ-2a» (card «В-117»): a short route names every stage it
                        scans, in the server's words; a shipped order names its stage
                        in the shipped line above. */}
                    {!counted.full && order.status !== 'shipped' && (
                        <p className="m-0 text-sm text-ink-muted">
                            {order.route_words ? `Скануємо: ${order.route_words}. ` : ''}
                            Готовність рахується за етапом «{counted.word}».
                        </p>
                    )}
                    {order.eta && <EtaBlock eta={order.eta} items={order.items} />}
                </div>
                <ItemsTable order={order} />
            </Card>

            {order.people && (
                <Card padding="lg" className="min-w-0">
                    <CardHeader
                        title="Хто робив"
                        subtitle="Пакети цього замовлення за скануваннями: хто, на якому етапі, скільки за день і за годину роботи."
                    />
                    {order.people.length === 0 ? (
                        <p className="m-0 text-sm text-ink-muted">
                            Пакети цього замовлення ще ніхто не сканував.
                        </p>
                    ) : (
                        <ProductivityTable rows={order.people} withNorm={false} />
                    )}
                </Card>
            )}

            <StockCard order={order} />

            <Card padding="lg" className="min-w-0">
                <CardHeader title="Файли" subtitle="Накладна першою." />
                <Files order={order} />
            </Card>

            <Card padding="lg" className="min-w-0">
                <CardHeader title="Історія" subtitle="Кожна зміна — хто, коли і що саме." />
                <Revisions order={order} />
            </Card>
        </div>
    );
}
