import { useEffect, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft } from 'lucide-react';

import { ApiError } from '@/api/client';
import {
    ordersApi,
    type OrderArticle,
    type OrderCheck,
    type OrderDetail,
    type OrderDraft,
} from '@/api/orders.api';
import { orderKeys } from '@/api/queryKeys';
import { Button, Card, Skeleton } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';

import { orderTitle } from '../words';
import OrderFiles, { type PendingFile } from './OrderFiles';
import OrderHeaderFields from './OrderHeaderFields';
import { focusSoon, qtyId, SEARCH_ID, type Line } from './entry';
import OrderLines from './OrderLines';
import PlaceBar from './PlaceBar';
import PlantAnswer, { type PlantState } from './PlantAnswer';
import { quantityOf } from './quantity';
import {
    refusalAnchor,
    refusalOf,
    scrollToRefusal,
    type OrderField,
    type Refusal,
} from './refusal';
import { FINE_POINTER, matchesNow, PHONE, useMedia } from './useMedia';
import { CHECK_DELAY_MS, mintToken, termWarning } from './press';

/** Two columns from here up (layout A, «Рядки»); below it one column and the press as a bar. */
const WIDE = '(min-width: 1280px)';
interface Question {
    items: { battery_id: number; quantity: number }[];
    due_date: string | null;
    order_id: number | null;
}

/** The key of the query that is not enabled yet: nothing typed is never sent. */
const NO_QUESTION: Question = { items: [], due_date: null, order_id: null };

const askPlant = (question: Question, signal?: AbortSignal): Promise<OrderCheck> =>
    ordersApi.checkStock(
        question.items,
        question.order_id === null
            ? { due_date: question.due_date }
            : { due_date: question.due_date, order_id: question.order_id },
        signal,
    );

const TEXTAREA =
    'w-full resize-y rounded-md border bg-surface-raised/50 px-4 py-3 text-base text-ink outline-none transition-colors focus:border-accent';

interface BodyProps {
    order: OrderDetail | null;
    lastCustomer: string;
    onCancel: () => void;
    onSaved: (id: number, notes: string[]) => void;
}

function OrderFormBody({ order, lastCustomer, onCancel, onSaved }: BodyProps) {
    const queryClient = useQueryClient();
    const editing = order !== null;
    const phone = useMedia(PHONE);
    const wide = useMedia(WIDE);

    const [customer, setCustomer] = useState(order?.customer ?? lastCustomer);
    const [externalNumber, setExternalNumber] = useState(order?.external_number ?? '');
    const [due, setDue] = useState(order?.due_date ?? '');
    const [note, setNote] = useState(order?.note ?? '');
    const [changeNote, setChangeNote] = useState('');
    const [lines, setLines] = useState<Line[]>(
        (order?.items ?? []).map((item) => ({
            battery_id: item.battery_id,
            article: item.article,
            display_name: item.display_name,
            color: null,
            media: null,
            quantity: item.quantity.toLocaleString('uk-UA'),
            made: item.made,
        })),
    );
    const [files, setFiles] = useState<PendingFile[]>([]);
    const [token, setToken] = useState(mintToken);
    const [refusal, setRefusal] = useState<Refusal | null>(null);
    const [unfilled, setUnfilled] = useState<ReadonlySet<number>>(new Set());

    const articles = useQuery({
        queryKey: orderKeys.articles(),
        queryFn: ordersApi.articles,
        staleTime: 5 * 60_000,
    });
    const customers = useQuery({
        queryKey: orderKeys.customers(),
        queryFn: ordersApi.customers,
        staleTime: 5 * 60_000,
        enabled: !editing,
    });

    // D2: on a desktop the search has the focus when the page opens; on touch
    // it does not — the keyboard would cover the page before it is read.
    const focused = useRef(false);
    useEffect(() => {
        if (focused.current || editing || !articles.isSuccess) return;
        focused.current = true;
        if (matchesNow(FINE_POINTER)) document.getElementById(SEARCH_ID)?.focus();
    }, [articles.isSuccess, editing]);

    /** Every change clears the refusal: it was the server's word about the values before it. */
    const touched = () => setRefusal(null);

    const filled = lines.length > 0 && lines.every((line) => quantityOf(line.quantity) !== null);
    const question: Question | null = filled
        ? {
              items: lines.map((line) => ({
                  battery_id: line.battery_id,
                  quantity: quantityOf(line.quantity) ?? 0,
              })),
              due_date: due || null,
              order_id: order?.id ?? null,
          }
        : null;
    const questionKey = question === null ? '' : JSON.stringify(question);

    // D3: one read 600 ms after the last change; `askNow` skips the wait.
    const [asked, setAsked] = useState<Question | null>(null);
    useEffect(() => {
        if (!questionKey) return undefined;
        const timer = window.setTimeout(
            () => setAsked(JSON.parse(questionKey) as Question),
            CHECK_DELAY_MS,
        );
        return () => window.clearTimeout(timer);
    }, [questionKey]);
    const askNow = (next: Question | null = question) => {
        if (next) setAsked(next);
    };

    const check = useQuery({
        queryKey: orderKeys.check(asked ?? NO_QUESTION),
        // The signal aborts this request when a newer question replaces it.
        queryFn: ({ signal }) => askPlant(asked ?? NO_QUESTION, signal),
        enabled: asked !== null,
        staleTime: 30_000,
        retry: false,
        refetchOnWindowFocus: false,
    });
    const current = asked !== null && questionKey === JSON.stringify(asked);
    const fresh = current && check.isSuccess && !check.isFetching ? check.data : null;
    const checkRefusal = current && check.isError ? refusalOf(check.error) : null;

    let plant: PlantState;
    if (question === null) plant = { kind: 'idle' };
    else if (fresh) plant = { kind: 'answer', check: fresh };
    else if (checkRefusal?.field === null)
        plant = {
            kind: 'failed',
            cause: checkRefusal.text,
            retry: () => void check.refetch(),
        };
    else if (checkRefusal) plant = { kind: 'idle' };
    else plant = { kind: 'waiting' };

    const short = !editing && fresh?.status === 'short';

    const draft = (): OrderDraft => ({
        customer,
        external_number: externalNumber.trim() || null,
        due_date: due || null,
        note,
        items: lines.map((line) => ({
            battery_id: line.battery_id,
            quantity: quantityOf(line.quantity) ?? 0,
        })),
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
            // D5: a press while the answer is still being computed waits for
            // it, and a short answer stops this once — the label is then the
            // danger one, and only that press sends `acknowledge_short`. A
            // check that failed does not stop the press: the server checks
            // again whatever the form showed.
            let answer = fresh;
            if (answer === null && question !== null) {
                setAsked(question);
                try {
                    answer = await queryClient.fetchQuery({
                        queryKey: orderKeys.check(question),
                        queryFn: ({ signal }) => askPlant(question, signal),
                        staleTime: 30_000,
                    });
                } catch {
                    answer = null;
                }
                if (answer?.status === 'short') return null;
            }
            const placed = await ordersApi.place(
                { ...draft(), client_token: token },
                answer?.status === 'short',
            );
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
            // A new press is a new order: the token is spent.
            setToken(mintToken());
            void queryClient.invalidateQueries({ queryKey: orderKeys.all });
            onSaved(result.id, result.notes);
        },
        // The words are the server's; where it names a field the sentence
        // stands there. The token stays: a retry after a lost answer must
        // return the first order, not place a second one. A refusal means the
        // shelf may have moved, so the plant is asked again.
        onError: (error) => {
            const next = refusalOf(error);
            setRefusal(next);
            scrollToRefusal(next);
            if (!editing && error instanceof ApiError && question !== null) {
                void queryClient.invalidateQueries({ queryKey: orderKeys.check(question) });
            }
        },
    });

    const press = () => {
        setRefusal(null);
        if (!editing && lines.length === 0) return;
        // D2: a quantity still empty is «not filled», not «refused»: the press
        // sends nothing and takes the focus to the first such line.
        const empty = lines.filter((line) => quantityOf(line.quantity) === null);
        if (empty.length > 0) {
            setUnfilled(new Set(empty.map((line) => line.battery_id)));
            const first = empty[0];
            if (first) {
                focusSoon(qtyId(first.battery_id));
                document
                    .getElementById(refusalAnchor('items', first.battery_id))
                    ?.scrollIntoView?.({ block: 'center' });
            }
            return;
        }
        save.mutate();
    };

    // Where each refusal stands: a field, a line, or above the press.
    const shown = refusal ?? (checkRefusal?.field ? checkRefusal : null);
    const fieldErrors: Partial<Record<OrderField, string>> = {};
    const lineErrors: Record<number, string> = {};
    for (const line of lines) {
        if (unfilled.has(line.battery_id) && quantityOf(line.quantity) === null) {
            lineErrors[line.battery_id] = 'Не вказано кількість';
        }
    }
    if (shown?.field === 'items' && shown.batteryId !== null)
        lineErrors[shown.batteryId] = shown.text;
    else if (shown?.field) fieldErrors[shown.field] = shown.text;

    const total = lines.reduce((sum, line) => sum + (quantityOf(line.quantity) ?? 0), 0);

    const addLine = (article: OrderArticle) => {
        touched();
        setLines((rows) => [
            ...rows,
            {
                battery_id: article.id,
                article: article.name,
                display_name: article.display_name,
                color: article.color ?? null,
                media: article.media,
                quantity: '',
                made: 0,
            },
        ]);
    };

    const setDueAndAsk = (iso: string) => {
        touched();
        setDue(iso);
        if (question) askNow({ ...question, due_date: iso || null });
    };

    // An order being corrected arrives without the card's colour mark and
    // photo; the catalogue supplies them once it has loaded.
    const card = new Map((articles.data ?? []).map((article) => [article.id, article]));
    const shownLines = lines.map((line) => {
        const article = card.get(line.battery_id);
        if (!article || (line.color !== null && line.media !== null)) return line;
        return {
            ...line,
            color: line.color ?? article.color ?? null,
            media: line.media ?? article.media,
        };
    });

    const linesBlock = (
        <OrderLines
            articles={{
                data: articles.data,
                isPending: articles.isPending,
                error: articles.isError ? stationErrorText(articles.error) : null,
            }}
            lines={shownLines}
            phone={phone}
            onAdd={addLine}
            onQuantity={(batteryId, text) => {
                touched();
                setLines((rows) =>
                    rows.map((row) =>
                        row.battery_id === batteryId ? { ...row, quantity: text } : row,
                    ),
                );
            }}
            onRemove={(batteryId) => {
                touched();
                setLines((rows) => rows.filter((row) => row.battery_id !== batteryId));
            }}
            onLeave={() => askNow()}
            lineErrors={lineErrors}
            itemsError={
                shown?.field === 'items' && shown.batteryId === null ? shown.text : undefined
            }
        />
    );

    const noteBlock = (
        <div className="flex flex-col gap-2">
            <label htmlFor={refusalAnchor('note')} className="text-base font-semibold text-ink">
                Примітка
            </label>
            <textarea
                id={refusalAnchor('note')}
                value={note}
                onChange={(e) => {
                    touched();
                    setNote(e.target.value);
                }}
                rows={2}
                aria-invalid={fieldErrors.note ? true : undefined}
                className={`${TEXTAREA} ${fieldErrors.note ? 'border-danger' : 'border-line'}`}
            />
            {fieldErrors.note && (
                <p role="alert" className="m-0 text-[13px] font-semibold text-danger sm:text-xs">
                    {fieldErrors.note}
                </p>
            )}
        </div>
    );
    const filesBlock = editing ? null : <OrderFiles files={files} onFiles={setFiles} />;

    const header = (
        <OrderHeaderFields
            customer={customer}
            onCustomer={(value) => {
                touched();
                setCustomer(value);
            }}
            customers={customers.data ?? []}
            externalNumber={externalNumber}
            onExternalNumber={(value) => {
                touched();
                setExternalNumber(value);
            }}
            due={due}
            onDue={(value) => {
                touched();
                setDue(value);
            }}
            onLeave={() => askNow()}
            errors={fieldErrors}
        />
    );
    const answer = <PlantAnswer state={plant} due={due || null} onSetDue={setDueAndAsk} />;
    const bar = (
        <PlaceBar
            editing={editing}
            short={short}
            total={total}
            due={due || null}
            lines={lines.length}
            phone={phone}
            wide={wide}
            pending={save.isPending}
            warning={termWarning(fresh, due || null)}
            refusal={shown?.field === null ? shown.text : null}
            changeNote={changeNote}
            onChangeNote={setChangeNote}
            onPress={press}
            onBack={onCancel}
        />
    );

    const cardBox = 'flex flex-col gap-6 rounded-lg border border-line bg-surface p-5';
    return (
        <div className="flex min-w-0 flex-col gap-4">
            <div className="flex flex-col items-start gap-2">
                <Button type="button" variant="ghost" size="sm" onClick={onCancel}>
                    <ArrowLeft size={16} aria-hidden="true" />
                    {editing ? 'До замовлення' : 'До списку'}
                </Button>
                <h2 className="m-0 text-xl font-semibold tracking-tight text-ink">
                    {editing ? `Виправити замовлення ${orderTitle(order)}` : 'Нове замовлення'}
                </h2>
            </div>
            {wide ? (
                <div className="grid grid-cols-[minmax(0,62fr)_minmax(0,38fr)] items-start gap-5">
                    <div className={cardBox}>
                        {linesBlock}
                        <div className="border-t border-line pt-6">{noteBlock}</div>
                        {filesBlock && (
                            <div className="border-t border-line pt-6">{filesBlock}</div>
                        )}
                    </div>
                    <div className="flex flex-col gap-4">
                        {header}
                        {answer}
                        {bar}
                    </div>
                </div>
            ) : (
                <div className="flex flex-col gap-4">
                    <div className={cardBox}>{linesBlock}</div>
                    {header}
                    {answer}
                    <div className={cardBox}>
                        {noteBlock}
                        {filesBlock && (
                            <div className="border-t border-line pt-6">{filesBlock}</div>
                        )}
                    </div>
                    {bar}
                </div>
            )}
        </div>
    );
}

/**
 * «Нове замовлення» and «Виправити» («У-9a», P-167, layout A, «Рядки») — one
 * page, not a modal: the lines first, then for whom and when, what the plant
 * answers, and the press that says what it places.
 *
 * Every refusal is the server's sentence, at the field it names or above the
 * press: the form keeps no copy of the rules (the range of a quantity, the
 * past term, the packs already made), so the screen and the route cannot
 * disagree.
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
