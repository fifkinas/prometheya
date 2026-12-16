import { useId, useState, type ReactNode } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Archive, ArchiveRestore } from 'lucide-react';

import { ordersApi, type CancelKind, type OrderDetail } from '@/api/orders.api';
import { orderKeys } from '@/api/queryKeys';
import { Button, Input, useConfirm, useToast } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';

import { refreshAfterOrderMove } from './orderMoves';
import { CANCEL_KIND_WORDS, CANCEL_KINDS, orderTitle, pieces } from './words';

/** The server's cap on either reason; the field stops there. */
const REASON_MAX = 300;

/** The in-place question under the acts: a head, what will happen, the reason, the press. */
function Question({ title, children }: { title: string; children: ReactNode }) {
    return (
        <section
            aria-label={title}
            className="mt-2 flex flex-col gap-3 border-t border-line pt-5 text-sm text-ink"
        >
            <h3 className="m-0 text-base font-semibold text-ink">{title}</h3>
            {children}
        </section>
    );
}

const Refused = ({ text }: { text: string | null }) =>
    text && (
        <p role="alert" className="m-0 text-sm font-semibold text-danger">
            {text}
        </p>
    );

/**
 * «Закрити замовлення» («ЗВ-9»): the customer took less and waits for no more.
 * Reversible («Продовжити замовлення»), so the one press is the act, and it
 * names what does not leave.
 */
function CloseQuestion({
    order,
    onDone,
    onLeave,
}: {
    order: OrderDetail;
    onDone: (detail: OrderDetail) => void;
    onLeave: () => void;
}) {
    const [reason, setReason] = useState('');
    const [missing, setMissing] = useState(false);
    const shipped = order.shipped ?? 0;
    const left = Math.max(0, order.total - shipped);
    const close = useMutation({
        mutationFn: () => ordersApi.close(order.id, reason.trim()),
        onSuccess: onDone,
    });
    return (
        <Question title={`Закрити замовлення ${orderTitle(order)}`}>
            <p className="m-0">
                <strong className="font-semibold text-warning">
                    Не відвантажено {pieces(left)} шт.
                </strong>{' '}
                Вони залишаться в записі замовлення: замовлено {pieces(order.total)}, відправлено{' '}
                {pieces(shipped)}.
                <br />
                <span className="text-ink-muted">
                    Замовлення перейде у «Відвантажено». Завод і замовник отримають повідомлення з
                    причиною. Відкрити його знову можна кнопкою «Продовжити замовлення».
                </span>
            </p>
            <form
                className="flex flex-col gap-3"
                onSubmit={(event) => {
                    event.preventDefault();
                    if (reason.trim() === '') setMissing(true);
                    else close.mutate();
                }}
            >
                <div className="max-w-[760px]">
                    <Input
                        label="Причина закриття"
                        value={reason}
                        maxLength={REASON_MAX}
                        onChange={(event) => {
                            setReason(event.target.value);
                            setMissing(false);
                        }}
                        error={missing ? 'Вкажіть причину закриття' : undefined}
                        hint={`Обовʼязково, до ${REASON_MAX} символів. Її видно у списку «Відвантажено».`}
                    />
                </div>
                <Refused text={close.isError ? stationErrorText(close.error) : null} />
                <div className="flex flex-wrap gap-3">
                    <Button type="submit" isLoading={close.isPending}>
                        Закрити, не відвантаживши {pieces(left)} шт
                    </Button>
                    <Button type="button" variant="ghost" onClick={onLeave}>
                        Залишити в роботі
                    </Button>
                </div>
            </form>
        </Question>
    );
}

/**
 * «Скасувати замовлення» («ЗВ-9»): one of four reasons, and the words only
 * «Інше» needs. Not reversible: the panel says what stays and what will not be
 * made, and the red press names the order it cancels.
 */
function CancelQuestion({
    order,
    onDone,
    onLeave,
}: {
    order: OrderDetail;
    onDone: (detail: OrderDetail) => void;
    onLeave: () => void;
}) {
    const group = useId();
    const [kind, setKind] = useState<CancelKind | null>(null);
    const [reason, setReason] = useState('');
    const [missing, setMissing] = useState<'kind' | 'reason' | null>(null);
    const shipped = order.shipped ?? 0;
    const cancel = useMutation({
        mutationFn: (chosen: CancelKind) => ordersApi.cancel(order.id, reason.trim(), chosen),
        onSuccess: onDone,
    });
    const title = `Скасувати замовлення ${orderTitle(order)}`;
    return (
        <Question title={title}>
            <p className="m-0">
                {shipped > 0 && (
                    <>
                        <strong className="font-semibold text-warning">
                            {pieces(shipped)} шт уже відправлено.
                        </strong>{' '}
                        Запис про відправку залишиться, решту{' '}
                        {pieces(Math.max(0, order.total - shipped))} шт завод не робитиме.
                        <br />
                    </>
                )}
                <span className="text-ink-muted">
                    Скасоване замовлення не повертають у роботу. Завод і замовник отримають
                    повідомлення з причиною.
                </span>
            </p>
            <form
                className="flex flex-col gap-3"
                onSubmit={(event) => {
                    event.preventDefault();
                    if (kind === null) setMissing('kind');
                    else if (kind === 'other' && reason.trim() === '') setMissing('reason');
                    else cancel.mutate(kind);
                }}
            >
                <fieldset className="m-0 flex flex-col gap-2 border-0 p-0">
                    <legend className="mb-2 p-0 text-sm font-semibold text-ink-muted">
                        Причина скасування
                    </legend>
                    <div className="flex flex-wrap gap-2">
                        {CANCEL_KINDS.map((one) => (
                            <label
                                key={one}
                                className={`flex min-h-11 cursor-pointer items-center gap-3 rounded-md border px-4 text-sm font-semibold text-ink has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-accent ${
                                    kind === one
                                        ? 'border-ink bg-surface'
                                        : 'border-line bg-surface-raised hover:border-line-strong'
                                }`}
                            >
                                <input
                                    type="radio"
                                    name={group}
                                    value={one}
                                    checked={kind === one}
                                    onChange={() => {
                                        setKind(one);
                                        setMissing(null);
                                    }}
                                    className="h-4 w-4 accent-ink"
                                />
                                {CANCEL_KIND_WORDS[one]}
                            </label>
                        ))}
                    </div>
                    {missing === 'kind' && (
                        <p role="alert" className="m-0 text-sm font-semibold text-danger">
                            Виберіть причину скасування
                        </p>
                    )}
                </fieldset>
                <div className="max-w-[760px]">
                    <Input
                        label="Що сталося"
                        value={reason}
                        maxLength={REASON_MAX}
                        onChange={(event) => {
                            setReason(event.target.value);
                            setMissing(null);
                        }}
                        error={missing === 'reason' ? 'Напишіть, що сталося' : undefined}
                        hint="Для «Інше» пояснення обовʼязкове. Для решти причин його можна не писати."
                    />
                </div>
                <Refused text={cancel.isError ? stationErrorText(cancel.error) : null} />
                <div className="flex flex-wrap gap-3">
                    <Button type="submit" variant="danger" isLoading={cancel.isPending}>
                        {title}
                    </Button>
                    <Button type="button" variant="ghost" onClick={onLeave}>
                        Не скасовувати
                    </Button>
                </div>
            </form>
        </Question>
    );
}

/**
 * What this viewer may do with the order, as the server's `acts` allow and
 * nothing else («У-2», «ЗВ-9»). An act the server greys stands with its reason.
 *
 * «ЗВ-1»: a server that sends `may_send` ships through «Відправки»; the old
 * whole-order button stays only for an older server. «Повторити замовлення»
 * (P-167 D8) stands on every order, any status: the new order is a draft of
 * its own («ЗВ-8»), so it replaces nothing and asks nothing.
 */
export function OrderActs({
    order,
    onEdit,
    onRepeat,
}: {
    order: OrderDetail;
    onEdit: () => void;
    onRepeat: (order: OrderDetail) => void;
}) {
    const queryClient = useQueryClient();
    const confirm = useConfirm();
    const toast = useToast();
    const [asking, setAsking] = useState<'close' | 'cancel' | null>(null);

    const settled = (detail: OrderDetail) => {
        setAsking(null);
        queryClient.setQueryData(orderKeys.one(detail.id), detail);
        // A close by hand and the old whole-order ship move the floor too (P-221).
        refreshAfterOrderMove(queryClient);
    };

    const ship = useMutation({ mutationFn: () => ordersApi.ship(order.id), onSuccess: settled });
    const archived = Boolean(order.archived_at);
    const shelve = useMutation({
        mutationFn: () => (archived ? ordersApi.unarchive(order.id) : ordersApi.archive(order.id)),
        onSuccess: (detail) => {
            settled(detail);
            toast.success(
                archived
                    ? `${orderTitle(order)} повернуто з архіву`
                    : `${orderTitle(order)} перенесено в архів`,
            );
        },
    });

    const { acts } = order;
    const oldShip = acts.may_send === undefined && (acts.may_ship || Boolean(acts.ship_refusal));
    const failed = ship.error ?? shelve.error;

    const askShip = async () => {
        const yes = await confirm({
            title: `Відвантажити замовлення ${orderTitle(order)}?`,
            message:
                'Замовлення закриється: змінити чи скасувати його вже не можна буде. Замовник і завод отримають повідомлення.',
            confirmLabel: 'Відвантажено',
        });
        if (yes) ship.mutate();
    };

    return (
        <div className="flex flex-col gap-3">
            <div className="flex flex-wrap items-center gap-3">
                {/* «ЗВ-7»: the same order goes on, in the correction form, under its number. */}
                {acts.may_continue && (
                    <Button variant="secondary" onClick={onEdit}>
                        Продовжити замовлення
                    </Button>
                )}
                {acts.may_edit && (
                    <Button variant="secondary" onClick={onEdit}>
                        Виправити
                    </Button>
                )}
                <Button variant="secondary" onClick={() => onRepeat(order)}>
                    Повторити замовлення
                </Button>
                {oldShip && (
                    <Button
                        variant="success"
                        disabled={!acts.may_ship}
                        isLoading={ship.isPending}
                        onClick={() => void askShip()}
                    >
                        Відвантажено
                    </Button>
                )}
                {(acts.may_close || acts.close_refusal) && (
                    <Button
                        variant="secondary"
                        disabled={!acts.may_close || asking === 'close'}
                        onClick={() => setAsking('close')}
                    >
                        Закрити замовлення
                    </Button>
                )}
                {acts.may_cancel && (
                    <Button
                        variant="ghost"
                        disabled={asking === 'cancel'}
                        onClick={() => setAsking('cancel')}
                    >
                        Скасувати замовлення
                    </Button>
                )}
                {(acts.may_archive || acts.may_unarchive) && (
                    <>
                        <Button
                            variant="secondary"
                            isLoading={shelve.isPending}
                            onClick={() => shelve.mutate()}
                        >
                            {archived ? (
                                <ArchiveRestore size={16} aria-hidden="true" />
                            ) : (
                                <Archive size={16} aria-hidden="true" />
                            )}
                            {archived ? 'Повернути з архіву' : 'В архів'}
                        </Button>
                        {!archived && (
                            <p className="m-0 text-sm text-ink-muted">
                                В архіві замовлення зберігається повністю і звідти повертається.
                            </p>
                        )}
                    </>
                )}
            </div>
            {oldShip && acts.ship_refusal && (
                <p className="m-0 text-sm text-ink-muted">{acts.ship_refusal}</p>
            )}
            {acts.close_refusal && (
                <p className="m-0 text-sm text-ink-muted">Закрити не можна. {acts.close_refusal}</p>
            )}
            <Refused text={failed ? stationErrorText(failed) : null} />
            {asking === 'close' && acts.may_close && (
                <CloseQuestion order={order} onDone={settled} onLeave={() => setAsking(null)} />
            )}
            {asking === 'cancel' && acts.may_cancel && (
                <CancelQuestion order={order} onDone={settled} onLeave={() => setAsking(null)} />
            )}
        </div>
    );
}
