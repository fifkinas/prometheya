import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { staffApi, type WorkerPayRate } from '@/api/staff.api';
import { directorKeys } from '@/api/queryKeys';
import { Button, DateField, Input, useToast } from '@/components/ui';
import { RATES_LOCKED_REASON } from '@/features/control-panel/sections/payments/payments.utils';
import { formatFullDate, todayKyivISO } from '@/lib/date';
import { PER_HOUR, perHour } from '@/lib/money';

interface PersonPayRateProps {
    workerId: number;
    /**
     * manage_pay_rates («БХ-2a»): setting, returning and withdrawing an entry.
     * Without it the buttons are drawn disabled with the reason under them;
     * the rate, its history and who set it stay readable.
     */
    canEdit: boolean;
}

/** Which inline form is open: none, a personal amount, or back to the post. */
type Editing = null | 'personal' | 'post';

/**
 * «Ставка» — the top of a person's «Оплати» («Щ», decision 7).
 *
 * What an hour of this person costs today and why: the post's rate, or a
 * personal amount that stands in for it from a date. A started entry stays as
 * history — a personal rate is ended by an entry «за посадою», never by
 * deleting it — because receipts and workbooks were priced by it. An entry
 * that has not started yet priced nothing, so the history offers
 * «Скасувати запис» beside it (reversible: it can simply be set again, so no
 * confirm).
 *
 * The forms are inline, not dialogs: two or three fields under the line they
 * change. A refusal is the server's sentence, shown as it came:
 * «На цю дату особиста ставка вже задана».
 */
export default function PersonPayRate({ workerId, canEdit }: PersonPayRateProps) {
    const toast = useToast();
    const queryClient = useQueryClient();
    const [editing, setEditing] = useState<Editing>(null);
    const [amount, setAmount] = useState('');
    const [validFrom, setValidFrom] = useState(todayKyivISO());
    const [note, setNote] = useState('');

    const query = useQuery({
        queryKey: directorKeys.workerPayRate(workerId),
        queryFn: () => staffApi.getWorkerPayRate(workerId),
    });

    const save = useMutation({
        mutationFn: (body: { amount: number | null; valid_from: string; note?: string }) =>
            staffApi.setWorkerPayRate(workerId, body),
        onSuccess: (_res, body) => {
            toast.success(
                body.amount === null
                    ? `Ставку посади повернуто з ${formatFullDate(body.valid_from)}`
                    : `Особиста ставка ${perHour(body.amount)} з ${formatFullDate(body.valid_from)}`,
            );
            setEditing(null);
            setAmount('');
            setNote('');
            // The rates list counts personal rates, and every unpaid day of
            // this person may now be priced differently.
            void queryClient.invalidateQueries({ queryKey: directorKeys.payRates() });
            void queryClient.invalidateQueries({ queryKey: directorKeys.allPayments });
        },
        onError: (error: Error) => toast.error(error.message, 6000),
    });

    const withdraw = useMutation({
        mutationFn: (validFrom: string) => staffApi.withdrawWorkerPayRate(workerId, validFrom),
        onSuccess: (_res, validFrom) => {
            toast.success(`Скасовано запис з ${formatFullDate(validFrom)}, що ще не діяв`);
            // The person's block sits under the list's key; a future entry
            // priced no day, so the payments need no refresh.
            void queryClient.invalidateQueries({ queryKey: directorKeys.payRates() });
        },
        onError: (error: Error) => toast.error(error.message, 6000),
    });

    if (query.isLoading) {
        return <p className="text-sm text-ink-muted">Ставка: завантаження…</p>;
    }
    if (query.isError || !query.data) {
        return (
            <p className="text-sm text-danger">
                Ставку не завантажено — немає зв'язку із сервером.{' '}
                <button type="button" className="underline" onClick={() => void query.refetch()}>
                    Спробувати ще раз
                </button>
            </p>
        );
    }

    const rate: WorkerPayRate = query.data;
    const today = todayKyivISO();
    const typedAmount = Number(amount.replace(',', '.'));
    const amountUsable = amount.trim() !== '' && Number.isFinite(typedAmount) && typedAmount > 0;

    const open = (next: Editing) => {
        setEditing(next);
        setAmount('');
        setNote('');
        setValidFrom(todayKyivISO());
    };

    return (
        <section aria-label="Ставка" className="flex flex-col gap-2 border-b border-line pb-4">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
                <span className="overline">Ставка</span>
                <span className="text-sm font-semibold">
                    {rate.personal
                        ? `Особиста: ${perHour(rate.now.amount)} з ${formatFullDate(rate.personal.valid_from)}`
                        : `За посадою: ${rate.post.label} ${perHour(rate.post.amount)}`}
                </span>
            </div>
            {rate.personal && (
                // Two sentences: the post's rate is a fact of the list with no
                // author here; the author, date and note belong to the
                // personal entry, which is what this person set.
                <div className="flex flex-col gap-0.5 text-xs text-ink-muted">
                    <p>
                        Ставка посади — {rate.post.label} {perHour(rate.post.amount)}.
                    </p>
                    <p>
                        Особиста ставка {perHour(rate.now.amount)} діє з{' '}
                        {formatFullDate(rate.personal.valid_from)}
                        {rate.personal.set_by_name ? `, задав ${rate.personal.set_by_name}` : ''}
                        {rate.personal.note ? ` — ${rate.personal.note}` : ''}.
                    </p>
                </div>
            )}
            {rate.next && (
                <p className="text-xs text-ink">
                    З {formatFullDate(rate.next.valid_from)} —{' '}
                    {rate.next.amount === null
                        ? 'за посадою'
                        : `особиста ${perHour(rate.next.amount)}`}
                </p>
            )}

            {editing === null && (
                <div className="flex flex-wrap gap-2">
                    <Button
                        variant="secondary"
                        size="sm"
                        disabled={!canEdit}
                        onClick={() => open('personal')}
                    >
                        Задати особисту ставку
                    </Button>
                    {rate.personal && (
                        <Button
                            variant="outline"
                            size="sm"
                            disabled={!canEdit}
                            onClick={() => open('post')}
                        >
                            Повернути ставку посади
                        </Button>
                    )}
                </div>
            )}
            {!canEdit && <p className="m-0 text-xs text-ink-muted">{RATES_LOCKED_REASON}</p>}

            {editing === 'personal' && (
                <form
                    className="flex flex-col gap-2"
                    onSubmit={(e) => {
                        e.preventDefault();
                        if (!amountUsable) return;
                        save.mutate({
                            amount: typedAmount,
                            valid_from: validFrom,
                            ...(note.trim() ? { note: note.trim() } : {}),
                        });
                    }}
                >
                    <div className="grid gap-2 sm:grid-cols-3">
                        <Input
                            label={`Сума, ${PER_HOUR}`}
                            inputSize="sm"
                            inputMode="decimal"
                            value={amount}
                            onChange={(e) => setAmount(e.target.value)}
                        />
                        <DateField
                            label="Діє з"
                            inputSize="sm"
                            value={validFrom}
                            onChange={(iso) => setValidFrom(iso ?? '')}
                        />
                        <Input
                            label="Примітка"
                            inputSize="sm"
                            maxLength={200}
                            value={note}
                            onChange={(e) => setNote(e.target.value)}
                        />
                    </div>
                    <p className="text-xs text-ink-muted">
                        Дата в минулому перерахує неоплачені дні з неї; оплачені не зміняться.
                    </p>
                    <div className="flex flex-wrap gap-2">
                        <Button
                            type="submit"
                            size="sm"
                            disabled={!amountUsable || !validFrom}
                            isLoading={save.isPending}
                        >
                            Зберегти особисту ставку
                        </Button>
                        <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            onClick={() => setEditing(null)}
                        >
                            Скасувати
                        </Button>
                    </div>
                </form>
            )}

            {editing === 'post' && (
                <form
                    className="flex flex-wrap items-end gap-2"
                    onSubmit={(e) => {
                        e.preventDefault();
                        save.mutate({
                            amount: null,
                            valid_from: validFrom,
                            ...(note.trim() ? { note: note.trim() } : {}),
                        });
                    }}
                >
                    <div className="w-44">
                        <DateField
                            label="Діє з"
                            inputSize="sm"
                            value={validFrom}
                            onChange={(iso) => setValidFrom(iso ?? '')}
                        />
                    </div>
                    <Button
                        type="submit"
                        size="sm"
                        disabled={!validFrom}
                        isLoading={save.isPending}
                    >
                        Повернути ставку посади з {validFrom ? formatFullDate(validFrom) : '…'}
                    </Button>
                    <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => setEditing(null)}
                    >
                        Скасувати
                    </Button>
                </form>
            )}

            {rate.history.length > 0 && (
                <details className="text-xs">
                    <summary className="cursor-pointer text-ink-muted">
                        Історія ставки ({rate.history.length})
                    </summary>
                    <ul className="mt-2 flex flex-col gap-1">
                        {rate.history.map((entry) =>
                            // ISO dates compare as strings; Kyiv's today, as the server's.
                            entry.valid_from > today ? (
                                <li key={entry.id} className="flex flex-wrap items-baseline gap-2">
                                    <span>
                                        з {formatFullDate(entry.valid_from)} —{' '}
                                        <span className="font-semibold">
                                            {entry.amount === null
                                                ? 'за посадою'
                                                : perHour(entry.amount)}
                                        </span>{' '}
                                        · ще не діє
                                    </span>
                                    <button
                                        type="button"
                                        className="text-accent-text underline disabled:opacity-50"
                                        disabled={!canEdit || withdraw.isPending}
                                        onClick={() => withdraw.mutate(entry.valid_from)}
                                    >
                                        Скасувати запис
                                    </button>
                                </li>
                            ) : (
                                <li key={entry.id}>
                                    з {formatFullDate(entry.valid_from)} —{' '}
                                    <span className="font-semibold">
                                        {entry.amount === null
                                            ? 'за посадою'
                                            : `особиста ${perHour(entry.amount)}`}
                                    </span>
                                    {entry.set_by_name ? `, задав ${entry.set_by_name}` : ''}
                                    {entry.note ? ` (${entry.note})` : ''}
                                </li>
                            ),
                        )}
                    </ul>
                </details>
            )}
        </section>
    );
}
