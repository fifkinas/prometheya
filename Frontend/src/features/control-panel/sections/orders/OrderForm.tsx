import { useId, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft } from 'lucide-react';

import {
    ORDER_FILE_MAX_BYTES,
    ordersApi,
    type OrderDetail,
    type OrderDraft,
    type OrderFileKind,
    type StockAnswer,
} from '@/api/orders.api';
import { orderKeys } from '@/api/queryKeys';
import { Button, Card, CardHeader, Input, Select, Skeleton } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';

import ArticlePicker from './ArticlePicker';
import OrderStockLines from './OrderStockLines';
import { FILE_KIND_WORDS, fileSize, orderTitle, pieces } from './words';

/** The server's own cap, so the eleventh file is refused before it is sent. */
const FILES_MAX = 10;

interface Row {
    battery_id: number;
    article: string;
    display_name: string | null;
    quantity: string;
    /** Packs already made on this order — what the quantity cannot go below. */
    made: number;
}

interface PendingFile {
    file: File;
    kind: OrderFileKind;
}

/** A stock answer and the items it was asked about — stale the moment a row changes. */
interface Checked {
    key: string;
    answer: StockAnswer;
}

const TEXTAREA =
    'w-full resize-y rounded-md border border-line bg-surface-raised/50 px-4 py-3 text-base text-ink outline-none transition-colors focus:border-accent';

/**
 * «1 500», «1500», «» → the integer the server judges. Anything that is not
 * digits goes as 0, so the refusal is the server's one sentence about the
 * range and not a second wording kept here.
 */
function quantityOf(text: string): number {
    const digits = text.replace(/\s/g, '');
    return /^\d{1,9}$/.test(digits) ? Number(digits) : 0;
}

interface BodyProps {
    order: OrderDetail | null;
    lastCustomer: string;
    onCancel: () => void;
    onSaved: (id: number, notes: string[]) => void;
}

function OrderFormBody({ order, lastCustomer, onCancel, onSaved }: BodyProps) {
    const queryClient = useQueryClient();
    const editing = order !== null;
    const ids = { due: useId(), items: useId(), note: useId(), change: useId(), file: useId() };
    const fileInput = useRef<HTMLInputElement>(null);

    const [customer, setCustomer] = useState(order?.customer ?? lastCustomer);
    const [externalNumber, setExternalNumber] = useState(order?.external_number ?? '');
    const [due, setDue] = useState(order?.due_date ?? '');
    const [note, setNote] = useState(order?.note ?? '');
    const [changeNote, setChangeNote] = useState('');
    const [rows, setRows] = useState<Row[]>(
        (order?.items ?? []).map((item) => ({
            battery_id: item.battery_id,
            article: item.article,
            display_name: item.display_name,
            quantity: String(item.quantity),
            made: item.made,
        })),
    );
    const [files, setFiles] = useState<PendingFile[]>([]);
    const [fileKind, setFileKind] = useState<OrderFileKind>('invoice');
    const [fileError, setFileError] = useState<string | null>(null);

    const draft = (): OrderDraft => ({
        customer,
        external_number: externalNumber.trim() || null,
        due_date: due || null,
        note,
        items: rows.map((row) => ({
            battery_id: row.battery_id,
            quantity: quantityOf(row.quantity),
        })),
    });

    const [checked, setChecked] = useState<Checked | null>(null);
    const itemsKey = JSON.stringify(draft().items);
    const fresh = checked !== null && checked.key === itemsKey ? checked.answer : null;

    const check = useMutation({
        mutationFn: async () => {
            const items = draft().items;
            return { key: JSON.stringify(items), answer: await ordersApi.checkStock(items) };
        },
        onSuccess: setChecked,
    });

    const save = useMutation({
        mutationFn: async (): Promise<{ id: number; notes: string[] } | null> => {
            if (order) {
                const saved = await ordersApi.correct(order.id, {
                    ...draft(),
                    change_note: changeNote.trim() || null,
                });
                return { id: saved.id, notes: [] };
            }
            // Nothing is placed on an answer the partner has not seen: without
            // a check of these very rows the press checks first, and a short
            // answer stops here so the lines and «Розмістити попри нестачу» show.
            let answer = fresh;
            if (answer === null) {
                const items = draft().items;
                answer = await ordersApi.checkStock(items);
                setChecked({ key: JSON.stringify(items), answer });
                if (answer.status === 'short') return null;
            }
            const placed = await ordersApi.place(draft(), answer.status === 'short');
            // The order stands once placed; a file that fails after it is
            // named on the order page, where «Прикріпити файл» repairs it.
            const notes: string[] = [];
            for (const pending of files) {
                try {
                    await ordersApi.attach(placed.id, pending.file, pending.kind);
                } catch (error) {
                    notes.push(`${pending.file.name}: ${stationErrorText(error)}`);
                }
            }
            return { id: placed.id, notes };
        },
        onSuccess: (result) => {
            if (result === null) return;
            void queryClient.invalidateQueries({ queryKey: orderKeys.all });
            onSaved(result.id, result.notes);
        },
        // The shelf may have changed between the check and the press (the
        // server refuses a short answer it was not told about): the lines are
        // read again so the refusal stands beside the numbers that caused it.
        onError: () => {
            if (!editing) check.mutate();
        },
    });

    const short = !editing && fresh?.status === 'short';
    // The owner's own word for the wait (02.10.2026, «У-2b»):
    // «вводит количество… ждёт… там снизу пишет „очікуйте“».
    // Both paths that ask the shelf say it — the button's own check, and the
    // one «Розмістити замовлення» runs first when there is no fresh answer —
    // and it stands in place of the hint or a stale answer until the new one
    // replaces it.
    const checking = check.isPending || (save.isPending && !editing && fresh === null);

    const addFiles = (picked: FileList | null) => {
        setFileError(null);
        const next = [...files];
        for (const file of Array.from(picked ?? [])) {
            if (next.length >= FILES_MAX) {
                setFileError(`До замовлення можна прикріпити до ${FILES_MAX} файлів.`);
                break;
            }
            if (file.size > ORDER_FILE_MAX_BYTES) {
                setFileError(`${file.name}: файл до 5 МБ — зменште його або зробіть PDF.`);
                continue;
            }
            next.push({ file, kind: fileKind });
        }
        setFiles(next);
        if (fileInput.current) fileInput.current.value = '';
    };

    const taken = new Set(rows.map((row) => row.battery_id));

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={editing ? `Виправити замовлення ${orderTitle(order)}` : 'Нове замовлення'}
                subtitle={
                    editing
                        ? 'Після збереження кожен, хто отримує замовлення, побачить у Telegram, що саме змінилося.'
                        : 'Після розміщення завод отримає замовлення в Telegram і побачить його в цьому розділі.'
                }
                action={
                    <Button variant="ghost" size="sm" onClick={onCancel}>
                        <ArrowLeft size={16} aria-hidden="true" />
                        {editing ? 'До замовлення' : 'До списку'}
                    </Button>
                }
            />
            <form
                className="flex flex-col gap-6"
                onSubmit={(event) => {
                    event.preventDefault();
                    save.mutate();
                }}
            >
                <div className="grid gap-4 md:grid-cols-2">
                    <Input
                        label="Замовник"
                        value={customer}
                        onChange={(e) => setCustomer(e.target.value)}
                        hint="Від кого це замовлення — фірма або людина."
                    />
                    <Input
                        label="Номер замовлення у замовника"
                        value={externalNumber}
                        onChange={(e) => setExternalNumber(e.target.value)}
                        hint="Необов'язково. Їхній номер, щоб обидві сторони казали про одне."
                    />
                    <Input
                        id={ids.due}
                        type="date"
                        label="Термін"
                        value={due}
                        onChange={(e) => setDue(e.target.value)}
                        hint="Необов'язково. До якого дня потрібне все замовлення."
                    />
                </div>

                <section aria-labelledby={ids.items} className="flex flex-col gap-3">
                    <h4 id={ids.items} className="m-0 text-base font-semibold text-ink">
                        Вироби
                    </h4>
                    {rows.length === 0 ? (
                        <p className="m-0 text-sm text-ink-muted">
                            Ще жодного виробу. Знайдіть його нижче і натисніть «Додати».
                        </p>
                    ) : (
                        <ul className="m-0 list-none divide-y divide-line rounded-lg border border-line p-0">
                            {rows.map((row, index) => (
                                <li
                                    key={row.battery_id}
                                    className="flex flex-wrap items-end gap-x-4 gap-y-2 px-3 py-3"
                                >
                                    <span className="flex min-w-0 flex-1 basis-48 flex-col">
                                        <span className="text-base font-semibold text-ink">
                                            {row.article}
                                        </span>
                                        {row.display_name && (
                                            <span className="text-sm text-ink-muted">
                                                {row.display_name}
                                            </span>
                                        )}
                                        {row.made > 0 && (
                                            <span className="text-sm text-ink-muted">
                                                уже виготовлено {pieces(row.made)} — менше вказати
                                                не можна
                                            </span>
                                        )}
                                    </span>
                                    <div className="w-36">
                                        <Input
                                            label="Кількість, шт"
                                            inputSize="sm"
                                            inputMode="numeric"
                                            value={row.quantity}
                                            onChange={(e) =>
                                                setRows(
                                                    rows.map((r, i) =>
                                                        i === index
                                                            ? { ...r, quantity: e.target.value }
                                                            : r,
                                                    ),
                                                )
                                            }
                                        />
                                    </div>
                                    <Button
                                        type="button"
                                        size="sm"
                                        variant="ghost"
                                        onClick={() => setRows(rows.filter((_, i) => i !== index))}
                                        aria-label={`Прибрати ${row.article}`}
                                    >
                                        Прибрати
                                    </Button>
                                </li>
                            ))}
                        </ul>
                    )}
                    <ArticlePicker
                        taken={taken}
                        onPick={(article) =>
                            setRows([
                                ...rows,
                                {
                                    battery_id: article.id,
                                    article: article.name,
                                    display_name: article.display_name,
                                    quantity: '',
                                    made: 0,
                                },
                            ])
                        }
                    />
                </section>

                <div className="flex flex-col gap-2">
                    <label htmlFor={ids.note} className="text-sm font-semibold text-ink">
                        Примітка
                    </label>
                    <textarea
                        id={ids.note}
                        value={note}
                        onChange={(e) => setNote(e.target.value)}
                        rows={3}
                        className={TEXTAREA}
                    />
                </div>

                {editing ? (
                    <div className="flex flex-col gap-2">
                        <label htmlFor={ids.change} className="text-sm font-semibold text-ink">
                            Пояснення до зміни
                        </label>
                        <textarea
                            id={ids.change}
                            value={changeNote}
                            onChange={(e) => setChangeNote(e.target.value)}
                            rows={2}
                            className={TEXTAREA}
                        />
                        <p className="m-0 text-xs text-ink-muted">
                            Необов'язково. Піде в Telegram під переліком змін.
                        </p>
                    </div>
                ) : (
                    <section aria-label="Файли" className="flex flex-col gap-3">
                        <h4 className="m-0 text-base font-semibold text-ink">Файли</h4>
                        <p className="m-0 text-sm text-ink-muted">
                            Накладна чи інший документ: PDF, зображення, Excel або Word, до 5 МБ
                            кожен, до {FILES_MAX} на замовлення. Прикріпляться одразу після
                            розміщення.
                        </p>
                        {files.length > 0 && (
                            <ul className="m-0 list-none divide-y divide-line rounded-lg border border-line p-0">
                                {files.map((pending, index) => (
                                    <li
                                        key={`${pending.file.name}-${index}`}
                                        className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2"
                                    >
                                        <span className="text-sm text-ink-muted">
                                            {FILE_KIND_WORDS[pending.kind]}
                                        </span>
                                        <span className="min-w-0 flex-1 truncate text-sm text-ink">
                                            {pending.file.name}
                                        </span>
                                        <span className="text-xs text-ink-subtle">
                                            {fileSize(pending.file.size)}
                                        </span>
                                        <Button
                                            type="button"
                                            size="sm"
                                            variant="ghost"
                                            onClick={() =>
                                                setFiles(files.filter((_, i) => i !== index))
                                            }
                                            aria-label={`Прибрати файл ${pending.file.name}`}
                                        >
                                            Прибрати
                                        </Button>
                                    </li>
                                ))}
                            </ul>
                        )}
                        <div className="flex flex-wrap items-end gap-3">
                            <div className="w-56">
                                <Select
                                    label="Що це за файл"
                                    selectSize="sm"
                                    value={fileKind}
                                    onChange={(e) => setFileKind(e.target.value as OrderFileKind)}
                                    options={[
                                        { value: 'invoice', label: 'Накладна' },
                                        { value: 'other', label: 'Інший документ' },
                                    ]}
                                />
                            </div>
                            <input
                                ref={fileInput}
                                id={ids.file}
                                type="file"
                                aria-label="Файл до замовлення"
                                multiple
                                className="sr-only"
                                accept=".pdf,.png,.jpg,.jpeg,.xlsx,.docx"
                                onChange={(e) => addFiles(e.target.files)}
                            />
                            <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                onClick={() => fileInput.current?.click()}
                            >
                                Вибрати файл
                            </Button>
                        </div>
                        {fileError && (
                            <p role="alert" className="m-0 text-sm font-semibold text-danger">
                                {fileError}
                            </p>
                        )}
                    </section>
                )}

                <section aria-label="Склад" className="flex flex-col gap-3">
                    <div className="flex flex-wrap items-center gap-3">
                        <h4 className="m-0 text-base font-semibold text-ink">Склад</h4>
                        <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            isLoading={check.isPending}
                            disabled={rows.length === 0 || save.isPending}
                            onClick={() => check.mutate()}
                        >
                            {fresh ? 'Перевірити склад ще раз' : 'Перевірити склад'}
                        </Button>
                    </div>
                    {checking ? (
                        <p role="status" className="m-0 text-sm font-semibold text-ink">
                            Очікуйте — рахуємо комплектуючі й перевіряємо склад…
                        </p>
                    ) : fresh ? (
                        <OrderStockLines answer={fresh} />
                    ) : (
                        <p className="m-0 text-sm text-ink-muted">
                            {checked
                                ? 'Вироби змінилися після перевірки — перевірте склад ще раз.'
                                : editing
                                  ? 'Скільки комплектуючих потрібно на ці вироби і чи вистачає їх на складі.'
                                  : 'Скільки комплектуючих потрібно на ці вироби і чи вистачає їх на складі. «Розмістити замовлення» спершу сама перевіряє склад.'}
                        </p>
                    )}
                    {check.isError && (
                        <p role="alert" className="m-0 text-sm font-semibold text-danger">
                            {stationErrorText(check.error)}
                        </p>
                    )}
                </section>

                {save.isError && (
                    <p role="alert" className="m-0 text-sm font-semibold text-danger">
                        {stationErrorText(save.error)}
                    </p>
                )}
                <div className="flex flex-wrap gap-3">
                    <Button
                        type="submit"
                        variant={short ? 'danger' : 'success'}
                        isLoading={save.isPending}
                    >
                        {editing
                            ? 'Зберегти зміни'
                            : short
                              ? 'Розмістити попри нестачу'
                              : 'Розмістити замовлення'}
                    </Button>
                    <Button
                        type="button"
                        variant="ghost"
                        onClick={onCancel}
                        disabled={save.isPending}
                    >
                        Скасувати
                    </Button>
                </div>
            </form>
        </Card>
    );
}

/**
 * «Нове замовлення» and «Виправити» — one form, a page and not a modal: seven
 * fields and a picker do not fit a dialog a phone can hold.
 *
 * Every refusal is the server's sentence, drawn under the button: the form
 * keeps no copy of the rules (the range of a quantity, the past due date, the
 * packs already made), so the screen and the route cannot disagree.
 */
export default function OrderForm({
    orderId,
    lastCustomer = '',
    onCancel,
    onSaved,
}: {
    orderId?: number;
    lastCustomer?: string;
    onCancel: () => void;
    onSaved: (id: number, notes: string[]) => void;
}) {
    const existing = useQuery({
        queryKey: orderKeys.one(orderId ?? 0),
        queryFn: () => ordersApi.get(orderId ?? 0),
        enabled: orderId !== undefined,
    });

    if (orderId === undefined) {
        return (
            <OrderFormBody
                order={null}
                lastCustomer={lastCustomer}
                onCancel={onCancel}
                onSaved={onSaved}
            />
        );
    }
    if (existing.isPending) return <Skeleton lines={4} className="h-[200px]" />;
    if (existing.isError) {
        return (
            <Card padding="lg">
                <p role="alert" className="m-0 text-sm font-semibold text-danger">
                    {stationErrorText(existing.error)}
                </p>
                <Button variant="ghost" size="sm" className="mt-3" onClick={onCancel}>
                    До замовлення
                </Button>
            </Card>
        );
    }
    return (
        <OrderFormBody
            key={existing.data.id}
            order={existing.data}
            lastCustomer=""
            onCancel={onCancel}
            onSaved={onSaved}
        />
    );
}
