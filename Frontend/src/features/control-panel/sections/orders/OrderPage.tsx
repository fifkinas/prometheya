import { useId, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft } from 'lucide-react';

import {
    ORDER_FILE_MAX_BYTES,
    ordersApi,
    type OrderDetail,
    type OrderFile,
    type OrderFileKind,
} from '@/api/orders.api';
import { orderKeys } from '@/api/queryKeys';
import {
    Badge,
    Button,
    Card,
    CardHeader,
    Input,
    Meter,
    Select,
    Skeleton,
    useConfirm,
} from '@/components/ui';
import { unitStageLabel } from '@/features/production/stageLabels';
import { stationErrorText } from '@/features/stations/stationErrors';
import { formatFullDate, todayKyivISO } from '@/lib/date';

import { kyivDayClock } from '../production/kyivClock';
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
                                <span className="block font-semibold text-ink">{item.article}</span>
                                {item.display_name && (
                                    <span className="block text-ink-muted">
                                        {item.display_name}
                                    </span>
                                )}
                            </th>
                            <td className="px-2 py-2 text-right font-semibold text-ink">
                                {pieces(item.quantity)}
                            </td>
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
    return (
        <div className="flex flex-col gap-5">
            <Card padding="lg" className="min-w-0">
                <CardHeader
                    title={
                        <span className="flex flex-wrap items-center gap-3">
                            Замовлення {orderTitle(order)}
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
                <div className="mb-4">
                    <Meter
                        label="Готово (пройшли ВТК)"
                        value={order.ready}
                        max={Math.max(order.total, 1)}
                        valueText={`${pieces(order.ready)} з ${pieces(order.total)}`}
                        tone="success"
                    />
                </div>
                <ItemsTable order={order} />
            </Card>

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
