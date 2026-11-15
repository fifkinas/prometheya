import { useId, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft } from 'lucide-react';

import {
    ORDER_FILE_MAX_BYTES,
    ordersApi,
    type OrderDetail,
    type OrderFile,
    type OrderFileKind,
    readiness,
} from '@/api/orders.api';
import { orderKeys } from '@/api/queryKeys';
import {
    Badge,
    Button,
    Card,
    CardHeader,
    Input,
    Select,
    Skeleton,
    useConfirm,
} from '@/components/ui';
import { unitStageLabel } from '@/features/production/stageLabels';
import { stationErrorText } from '@/features/stations/stationErrors';
import { formatFullDate, todayKyivISO } from '@/lib/date';

import { kyivDayClock } from '../production/kyivClock';
import ProductivityTable from '../production/ProductivityTable';
import { amount } from './amount';
import { EtaBlock, OrderProgress } from './OrderProgress';
import OrderStockLines from './OrderStockLines';
import {
    FILE_KIND_WORDS,
    FLOW_STAGES,
    SPOILED_STAGES,
    STATUS_TONES,
    STATUS_WORDS,
    fileSize,
    isOverdue,
    orderTitle,
    pieces,
} from './words';

/** The items with a count per stage — the spoiled columns only when one is not zero. */
function ItemsTable({ order }: { order: OrderDetail }) {
    const spoiled = SPOILED_STAGES.filter((stage) =>
        order.items.some((item) => (item.counts[stage] ?? 0) > 0),
    );
    const stages = [...FLOW_STAGES, ...spoiled];
    // «ЗВ-2a»: the thin bar on every article line, when the server sends one
    // and the order is not cancelled (a cancelled order draws no bar).
    const staged = order.status !== 'cancelled' && order.items.some((item) => item.bar);
    const total = (stage: string) =>
        order.items.reduce((sum, item) => sum + (item.counts[stage] ?? 0), 0);
    return (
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
                        {stages.map((stage) => (
                            <th
                                key={stage}
                                scope="col"
                                className="px-2 py-2 text-right font-semibold"
                            >
                                {unitStageLabel(stage)}
                            </th>
                        ))}
                    </tr>
                </thead>
                <tbody>
                    {order.items.map((item) => (
                        <tr key={item.battery_id} className="border-b border-line">
                            <th scope="row" className="py-2 pr-4 text-left font-normal">
                                <span className="block font-mono font-semibold text-ink">
                                    {item.article}
                                </span>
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
                            {stages.map((stage) => (
                                <td key={stage} className="px-2 py-2 text-right text-ink">
                                    {pieces(item.counts[stage] ?? 0)}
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
                            {stages.map((stage) => (
                                <td key={stage} className="px-2 py-2 text-right font-semibold">
                                    {pieces(total(stage))}
                                </td>
                            ))}
                        </tr>
                    </tfoot>
                )}
            </table>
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
            setError(`${file.name}: файл до 5 МБ — зменште його або зробіть PDF.`);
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
                    <Input
                        type="date"
                        label="Довеземо до"
                        inputSize="sm"
                        value={eta}
                        onChange={(e) => setEta(e.target.value)}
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

/** «Виправити», «Скасувати», «Відвантажено» — as the server's `acts` allow, nothing else. */
function Acts({ order, onEdit }: { order: OrderDetail; onEdit: () => void }) {
    const queryClient = useQueryClient();
    const confirm = useConfirm();
    const [cancelling, setCancelling] = useState(false);
    const [reason, setReason] = useState('');
    const [error, setError] = useState<string | null>(null);

    const settled = (detail: OrderDetail) => {
        queryClient.setQueryData(orderKeys.one(detail.id), detail);
        void queryClient.invalidateQueries({ queryKey: orderKeys.all });
    };

    const cancel = useMutation({
        mutationFn: () => ordersApi.cancel(order.id, reason),
        onSuccess: (detail) => {
            setCancelling(false);
            settled(detail);
        },
        onError: (e) => setError(stationErrorText(e)),
    });
    const ship = useMutation({
        mutationFn: () => ordersApi.ship(order.id),
        onSuccess: settled,
        onError: (e) => setError(stationErrorText(e)),
    });

    const { acts } = order;
    if (!acts.may_edit && !acts.may_cancel && !acts.may_ship && !acts.ship_refusal) return null;

    const askShip = async () => {
        setError(null);
        const yes = await confirm({
            title: `Відвантажити замовлення ${orderTitle(order)}?`,
            message:
                'Замовлення закриється: змінити чи скасувати його вже не можна буде. Замовник і завод отримають повідомлення.',
            confirmLabel: 'Відвантажено',
        });
        if (yes) ship.mutate();
    };

    const askCancel = async () => {
        setError(null);
        const yes = await confirm({
            title: `Скасувати замовлення ${orderTitle(order)}?`,
            message:
                'Скасоване замовлення не повертається — щоб продовжити, оформлюють нове. Замовник і завод отримають повідомлення з причиною.',
            confirmLabel: 'Скасувати замовлення',
            danger: true,
        });
        if (yes) cancel.mutate();
    };

    return (
        <div className="flex flex-col gap-3">
            <div className="flex flex-wrap items-center gap-3">
                {acts.may_edit && (
                    <Button variant="outline" onClick={onEdit}>
                        Виправити
                    </Button>
                )}
                {(acts.may_ship || acts.ship_refusal) && (
                    <Button
                        variant="success"
                        disabled={!acts.may_ship}
                        isLoading={ship.isPending}
                        onClick={() => void askShip()}
                    >
                        Відвантажено
                    </Button>
                )}
                {acts.may_cancel && !cancelling && (
                    <Button
                        variant="ghost"
                        onClick={() => {
                            setError(null);
                            setCancelling(true);
                        }}
                    >
                        Скасувати замовлення
                    </Button>
                )}
            </div>
            {acts.ship_refusal && <p className="m-0 text-sm text-ink-muted">{acts.ship_refusal}</p>}
            {cancelling && (
                <div className="flex flex-wrap items-end gap-3">
                    <div className="min-w-0 flex-1 basis-64">
                        <Input
                            label="Причина скасування"
                            value={reason}
                            onChange={(e) => setReason(e.target.value)}
                            hint="Її прочитають замовник і завод."
                        />
                    </div>
                    <Button
                        variant="danger"
                        isLoading={cancel.isPending}
                        onClick={() => void askCancel()}
                    >
                        Скасувати замовлення
                    </Button>
                    <Button variant="ghost" onClick={() => setCancelling(false)}>
                        Не скасовувати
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
}: {
    id: number;
    notes: string[];
    onBack: () => void;
    onEdit: () => void;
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
    return (
        <div className="flex flex-col gap-5">
            <Card padding="lg" className="min-w-0">
                <CardHeader
                    title={
                        <span className="flex flex-wrap items-center gap-3">
                            <span>
                                Замовлення <span className="font-mono">{orderTitle(order)}</span>
                            </span>
                            <Badge tone={STATUS_TONES[order.status]} size="sm">
                                {STATUS_WORDS[order.status]}
                            </Badge>
                        </span>
                    }
                    subtitle={order.customer}
                    action={back}
                />
                <dl className="m-0 grid gap-x-6 gap-y-2 text-sm sm:grid-cols-[max-content_1fr]">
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
                        {order.cancel_reason ? `: ${order.cancel_reason}` : ''}
                    </p>
                )}
                {order.status === 'shipped' && (
                    <p className="mt-4 mb-0 rounded-md border border-success/30 bg-success/10 px-4 py-3 text-sm text-ink">
                        Відвантажено {kyivDayClock(order.shipped_at)} · {order.shipped_by_name}
                        {counted.shippedStage !== null && counted.shippedStage !== 'ready' && (
                            <>
                                <br />
                                Відвантажено за етапом «{counted.word}».
                            </>
                        )}
                    </p>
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
                    <Acts order={order} onEdit={onEdit} />
                </div>
            </Card>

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
                        subtitle="Пакети цього замовлення за скануваннями — хто, на якому етапі, з яким темпом."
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
