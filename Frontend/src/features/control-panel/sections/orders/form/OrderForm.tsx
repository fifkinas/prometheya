import { useEffect, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, Check } from 'lucide-react';

import { ApiError } from '@/api/client';
import {
    FULL_LINE,
    orderRoute,
    ordersApi,
    type OrderArticle,
    type OrderCheck,
    type OrderDetail,
    type OrderDraft,
    type OrderRoute,
} from '@/api/orders.api';
import { orderKeys } from '@/api/queryKeys';
import { Button, Card, Skeleton } from '@/components/ui';
import { storedDraftQuery } from '@/features/panel/queries/orderDrafts';
import { stationErrorText } from '@/features/stations/stationErrors';
import { formatFullDate, todayKyivISO } from '@/lib/date';

import { OrderNo } from '../OrderNo';
import { refreshAfterOrderMove } from '../orderMoves';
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
import ScanStages from './ScanStages';
import { FINE_POINTER, matchesNow, PHONE, useMedia } from './useMedia';
import { CHECK_DELAY_MS, mintToken, termWarning } from './press';
import { newerDraft, readLocal, toFields } from './draftStore';
import { draftStatusWords } from './draftWords';
import { useDraftAutosave } from './useDraftAutosave';
import { useDraftOwner, type DraftFields } from './useOrderDraft';

/** Two columns from here up (layout A, «Рядки»); below it one column and the press as a bar. */
const WIDE = '(min-width: 1280px)';
interface Question {
    items: { battery_id: number; quantity: number }[];
    due_date: string | null;
    order_id: number | null;
    /** «ЗВ-5»: the ticks as they stand — the date is walked over them. */
    route: OrderRoute;
}

/** The key of the query that is not enabled yet: nothing typed is never sent. */
const NO_QUESTION: Question = { items: [], due_date: null, order_id: null, route: FULL_LINE };

const askPlant = (question: Question, signal?: AbortSignal): Promise<OrderCheck> =>
    ordersApi.checkStock(
        question.items,
        question.order_id === null
            ? { due_date: question.due_date, route: question.route }
            : { due_date: question.due_date, order_id: question.order_id, route: question.route },
        signal,
    );

const TEXTAREA =
    'field-sizing-content min-h-[74px] w-full resize-y rounded-md border bg-surface-raised/50 px-4 py-3 text-base text-ink outline-none transition-colors focus:border-accent';

/** An order's lines as the form holds them; the colour mark and photo come from the catalogue. */
const linesOf = (items: OrderDetail['items'], made: boolean): Line[] =>
    items.map((item) => ({
        battery_id: item.battery_id,
        article: item.article,
        display_name: item.display_name,
        color: null,
        media: null,
        quantity: item.quantity.toLocaleString('uk-UA'),
        made: made ? item.made : 0,
    }));

/** D8: a line whose card is no longer active is skipped, and named. */
const retiredWords = (article: string): string =>
    `${article} більше не замовляється — рядок пропущено`;

/** Where a form starts: an order to correct, an opened draft, a repeated order, or nothing. */
type Start =
    | { kind: 'edit'; order: OrderDetail }
    /** `at` is the moment the server took these very fields; null for this browser's copy. */
    | { kind: 'draft'; draft: DraftFields; at: string | null }
    | { kind: 'repeat'; order: OrderDetail }
    | { kind: 'empty' };

interface BodyProps {
    start: Start;
    lastCustomer: string;
    owner: string | null;
    onCancel: () => void;
    onSaved: (id: number, notes: string[]) => void;
}

function OrderFormBody({ start, lastCustomer, owner, onCancel, onSaved }: BodyProps) {
    const queryClient = useQueryClient();
    const order = start.kind === 'edit' ? start.order : null;
    const editing = order !== null;
    // «ЗВ-7» (P-183 C1, C3): a shipped order is continued by this same form; a
    // term already past is not carried silently — it opens empty and says so.
    const continuing = order?.status === 'shipped';
    const lapsed =
        continuing && order.due_date !== null && order.due_date < todayKyivISO()
            ? order.due_date
            : null;
    const draft = start.kind === 'draft' ? start.draft : null;
    const repeat = start.kind === 'repeat' ? start.order : null;
    const phone = useMedia(PHONE);
    const wide = useMedia(WIDE);

    // D8: a repeated order brings its customer and lines; the term, their
    // number and the note start empty — they belong to the order repeated.
    // A new order's customer is the last one placed until the person types:
    // null holds the field on that default, which the orders list may bring
    // after the form opened. A default the app filled in is not the person's
    // typing, so it neither counts as a draft nor is overwritten once typed.
    const [typedCustomer, setTypedCustomer] = useState<string | null>(
        order?.customer ?? draft?.customer ?? repeat?.customer ?? null,
    );
    const customer = typedCustomer ?? lastCustomer;
    const [externalNumber, setExternalNumber] = useState(
        order?.external_number ?? draft?.external_number ?? '',
    );
    const [due, setDue] = useState(lapsed ? '' : (order?.due_date ?? draft?.due ?? ''));
    const [note, setNote] = useState(order?.note ?? draft?.note ?? '');
    const [changeNote, setChangeNote] = useState('');
    const [lines, setLines] = useState<Line[]>(() => {
        if (order) return linesOf(order.items, true);
        if (draft) return draft.lines;
        if (repeat) return linesOf(repeat.items, false);
        return [];
    });
    // «ЗВ-5»: the order's own ticks; a new order — a repeat too — starts on the four work
    // stages, a draft keeps what was ticked.
    const [route, setRoute] = useState<OrderRoute>(() =>
        order ? orderRoute(order) : (draft?.route ?? FULL_LINE),
    );
    const [files, setFiles] = useState<PendingFile[]>([]);
    // D7: the token is minted with the form and kept in its draft, so a reload
    // followed by the press still sends the first one. One mounted form is one
    // token: a placement leaves the form, and the next one mints its own.
    const [token] = useState(() => draft?.token ?? mintToken());
    const [refusal, setRefusal] = useState<Refusal | null>(null);
    const [unfilled, setUnfilled] = useState<ReadonlySet<number>>(new Set());
    const [termReadable, setTermReadable] = useState(true);
    // Lines brought by a draft or a repeat wait for the catalogue: a card no
    // longer active is skipped before anything is asked or placed.
    const [vetting, setVetting] = useState(draft !== null || repeat !== null);
    const [skipped, setSkipped] = useState<string[]>([]);

    // «ЗВ-8»: the form saves itself to the server as a draft of its own. A file
    // cannot be kept, only how many there were: the count a lost form left
    // stays until files are chosen again.
    const filesBefore = draft?.files ?? 0;
    const draftSaver = useDraftAutosave({
        owner: editing ? null : owner,
        fields: {
            customer,
            external_number: externalNumber,
            due,
            note,
            lines,
            token,
            files: files.length || filesBefore,
            route,
        },
        defaultCustomer: lastCustomer,
        ...(start.kind === 'draft' && start.at !== null
            ? { stored: { fields: start.draft, at: start.at } }
            : {}),
        opened: start.kind === 'draft',
        enabled: !editing,
    });

    const articles = useQuery({
        queryKey: orderKeys.articles(),
        queryFn: ordersApi.articles,
        staleTime: 5 * 60_000,
    });
    if (vetting && (articles.isSuccess || articles.isError)) {
        setVetting(false);
        if (articles.isSuccess) {
            const active = new Set(articles.data.map((article) => article.id));
            const retired = lines.filter((line) => !active.has(line.battery_id));
            if (retired.length > 0) {
                setSkipped(retired.map((line) => retiredWords(line.article)));
                setLines(lines.filter((line) => active.has(line.battery_id)));
            }
        }
    }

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

    const filled =
        !vetting && lines.length > 0 && lines.every((line) => quantityOf(line.quantity) !== null);
    const question: Question | null = filled
        ? {
              items: lines.map((line) => ({
                  battery_id: line.battery_id,
                  quantity: quantityOf(line.quantity) ?? 0,
              })),
              due_date: due || null,
              order_id: order?.id ?? null,
              route,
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

    const body = (): OrderDraft => ({
        customer,
        external_number: externalNumber.trim() || null,
        due_date: due || null,
        note,
        items: lines.map((line) => ({
            battery_id: line.battery_id,
            quantity: quantityOf(line.quantity) ?? 0,
        })),
        route,
    });

    const save = useMutation({
        mutationFn: async (): Promise<{ id: number; notes: string[] } | null> => {
            if (order) {
                const saved = await ordersApi.correct(order.id, {
                    ...body(),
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
            // The save in the air lands first: a draft written after its own
            // order would stay in the list as one nobody can place.
            await draftSaver.settle();
            const placed = await ordersApi.place(
                { ...body(), client_token: token },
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
            // The server took the draft with the order; a refusal keeps it.
            if (!editing) draftSaver.placed();
            // A continued order (or a corrected route) moves what the floor
            // presumes shipped (P-221).
            refreshAfterOrderMove(queryClient);
            onSaved(result.id, result.notes);
        },
        // The words are the server's; where it names a field the sentence
        // stands there. The token stays: a retry after a lost answer must
        // return the first order, not place a second one. A refusal means the
        // shelf may have moved, so the plant is asked again.
        onError: (error) => {
            if (!editing) draftSaver.resume();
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
        // D14: a term somebody typed and the field could not read places
        // nothing — the error stands at «Термін» and the focus goes there.
        if (!termReadable) {
            focusSoon(refusalAnchor('due_date'));
            document
                .getElementById(refusalAnchor('due_date'))
                ?.scrollIntoView?.({ block: 'center' });
            return;
        }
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

    // A tick is one deliberate move: the plant is asked at once, not after the typing pause.
    const setRouteAndAsk = (next: OrderRoute) => {
        touched();
        setRoute(next);
        if (question) askNow({ ...question, route: next });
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
                setTypedCustomer(value);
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
            onTermReadable={setTermReadable}
            onLeave={() => askNow()}
            errors={fieldErrors}
            dueNote={
                lapsed && !due
                    ? `Термін ${formatFullDate(lapsed)} минув — вкажіть новий або залиште порожнім`
                    : null
            }
        />
    );
    const stages = <ScanStages route={route} onChange={setRouteAndAsk} error={fieldErrors.route} />;
    const answer = <PlantAnswer state={plant} due={due || null} onSetDue={setDueAndAsk} />;
    const { status } = draftSaver;
    const saved = editing ? null : draftStatusWords(status, todayKyivISO());
    // Promised only while something really keeps the text.
    const back =
        status.kind === 'idle' || (status.kind === 'failed' && !status.kept)
            ? 'До списку'
            : 'До списку, чернетка залишиться';
    const bar = (
        <PlaceBar
            editing={editing}
            continuing={continuing}
            short={short}
            total={total}
            due={due || null}
            lines={lines.length}
            phone={phone}
            wide={wide}
            pending={save.isPending}
            warning={termWarning(fresh, due || null)}
            refusal={shown?.field === null ? shown.text : null}
            backLabel={editing ? 'Скасувати' : back}
            changeNote={changeNote}
            onChangeNote={setChangeNote}
            onPress={press}
            onBack={onCancel}
        />
    );

    // What an opened draft or a repeat could not bring. In two columns it heads
    // the left one, so the right column stands where it stands without it.
    const filesLost = filesBefore > 0 && files.length === 0;
    const band = !editing && (filesLost || skipped.length > 0) && (
        <div
            role="status"
            className="flex flex-col gap-1 rounded-lg border border-line bg-surface-raised px-4 py-3 text-sm text-ink"
        >
            {filesLost && <p className="m-0">Файли доведеться вибрати знову</p>}
            {skipped.map((sentence) => (
                <p key={sentence} className="m-0 font-semibold">
                    {sentence}
                </p>
            ))}
        </div>
    );

    const cardBox = 'flex flex-col gap-6 rounded-lg border border-line bg-surface p-5';
    return (
        <div className="flex min-w-0 flex-col gap-4">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
                <h2 className="m-0 text-xl font-semibold tracking-tight text-ink">
                    {order ? (
                        <>
                            {continuing ? 'Продовжити замовлення' : 'Виправити замовлення'}{' '}
                            <OrderNo id={order.id} />
                        </>
                    ) : (
                        'Нове замовлення'
                    )}
                </h2>
                {saved && (
                    <p
                        role="status"
                        className={`m-0 flex max-w-[70ch] items-center gap-2 text-sm ${
                            status.kind === 'failed'
                                ? 'font-semibold text-danger'
                                : status.kind === 'saved'
                                  ? 'text-success'
                                  : 'text-ink-muted'
                        }`}
                    >
                        {status.kind === 'saved' && <Check size={16} aria-hidden="true" />}
                        {saved}
                    </p>
                )}
                <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="ml-auto"
                    onClick={onCancel}
                >
                    <ArrowLeft size={16} aria-hidden="true" />
                    {editing ? 'До замовлення' : back}
                </Button>
                {continuing && (
                    <p className="m-0 max-w-[70ch] basis-full text-sm text-ink">
                        Замовлення відвантажено повністю. Збільште кількість або додайте виріб —
                        воно повернеться в роботу під тим самим номером.
                    </p>
                )}
            </div>
            {wide ? (
                <div className="grid grid-cols-[minmax(0,62fr)_minmax(0,38fr)] items-start gap-5">
                    <div className="flex min-w-0 flex-col gap-4">
                        {band}
                        <div className={cardBox}>
                            {linesBlock}
                            <div className="border-t border-line pt-6">{noteBlock}</div>
                            {filesBlock && (
                                <div className="border-t border-line pt-6">{filesBlock}</div>
                            )}
                        </div>
                    </div>
                    <div className="flex flex-col gap-4">
                        {header}
                        {stages}
                        {answer}
                        {bar}
                    </div>
                </div>
            ) : (
                <div className="flex flex-col gap-4">
                    {band}
                    <div className={cardBox}>{linesBlock}</div>
                    {header}
                    {stages}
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

/** An opened draft that could not be read: why, and the way back to the list. */
function Unread({ text, label, onBack }: { text: string; label: string; onBack: () => void }) {
    return (
        <Card padding="lg">
            <p role="alert" className="m-0 text-sm font-semibold text-danger">
                {text}
            </p>
            <Button variant="ghost" size="sm" className="mt-3" onClick={onBack}>
                {label}
            </Button>
        </Card>
    );
}

/**
 * «Продовжити» on a row of «Чернетки» («ЗВ-8»): the server's fields, or this
 * browser's where it holds a later text the server has not taken.
 */
function OpenedDraft({
    token,
    owner,
    lastCustomer,
    onCancel,
    onSaved,
}: Omit<BodyProps, 'start'> & { token: string }) {
    const stored = useQuery(storedDraftQuery(token));
    const [local] = useState(() => readLocal(owner, token));
    if (stored.isPending) return <Skeleton lines={4} className="h-[200px]" />;
    const opened = newerDraft(stored.data ?? null, local);
    if (opened === null) {
        return <Unread text={stationErrorText(stored.error)} label="До списку" onBack={onCancel} />;
    }
    return (
        <OrderFormBody
            start={{
                kind: 'draft',
                draft: toFields(opened.payload),
                at: opened.from === 'server' ? (opened.payload.saved_at ?? null) : null,
            }}
            lastCustomer={lastCustomer}
            owner={owner}
            onCancel={onCancel}
            onSaved={onSaved}
        />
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
    draft,
    repeat,
    lastCustomer = '',
    onCancel,
    onSaved,
}: {
    orderId?: number;
    /** «Продовжити» («ЗВ-8»): the token of the draft to open. The caller keys the form by it. */
    draft?: string | undefined;
    /** «Повторити замовлення» (D8): a new order with this one's customer and lines. */
    repeat?: OrderDetail | undefined;
    lastCustomer?: string;
    onCancel: () => void;
    onSaved: (id: number, notes: string[]) => void;
}) {
    const owner = useDraftOwner();
    const existing = useQuery({
        queryKey: orderKeys.one(orderId ?? 0),
        queryFn: () => ordersApi.get(orderId ?? 0),
        enabled: orderId !== undefined,
    });

    if (draft !== undefined) {
        return (
            <OpenedDraft
                token={draft}
                owner={owner}
                lastCustomer={lastCustomer}
                onCancel={onCancel}
                onSaved={onSaved}
            />
        );
    }
    if (orderId === undefined) {
        return (
            <OrderFormBody
                start={repeat ? { kind: 'repeat', order: repeat } : { kind: 'empty' }}
                lastCustomer={lastCustomer}
                owner={owner}
                onCancel={onCancel}
                onSaved={onSaved}
            />
        );
    }
    if (existing.isPending) return <Skeleton lines={4} className="h-[200px]" />;
    if (existing.isError) {
        return (
            <Unread
                text={stationErrorText(existing.error)}
                label="До замовлення"
                onBack={onCancel}
            />
        );
    }
    return (
        <OrderFormBody
            key={existing.data.id}
            start={{ kind: 'edit', order: existing.data }}
            lastCustomer=""
            owner={null}
            onCancel={onCancel}
            onSaved={onSaved}
        />
    );
}
