import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Wallet } from 'lucide-react';

import { directorApi, type PayRateRow } from '@/api/director.api';
import { directorKeys, staffKeys } from '@/api/queryKeys';
import { Button, Card, CardHeader, DateField, Input, Skeleton, useToast } from '@/components/ui';
import { RATES_LOCKED_REASON } from '@/features/control-panel/sections/payments/payments.utils';
import { formatFullDate, todayKyivISO } from '@/lib/date';
import { PER_HOUR, perHour } from '@/lib/money';

interface SalaryRatesPanelProps {
    /**
     * Opens one person's «Оплати» — the same panel their card's tab draws,
     * whose top is the «Ставка» block. Absent — the names are plain text.
     */
    onOpenPerson?: (person: { id: number; name: string }) => void;
    /**
     * manage_pay_rates («БХ-2a»): every write of the list. Without it each
     * button is drawn disabled and the reason stands above the list — the
     * accountant reads the rates she pays by and changes none. Absent — true,
     * for a caller that drew the card before the right existed.
     */
    canEdit?: boolean;
}

/** The one inline form open on the card: a row's amount or name, or a new rate. */
type Editing = { kind: 'amount' | 'rename'; rateId: number } | { kind: 'add' } | null;

/** The columns of a rate's line from md: up; below it each rate is a card. */
const RATE_COLUMNS =
    'md:grid-cols-[minmax(0,1.2fr)_minmax(0,1.2fr)_7rem_minmax(0,2fr)_4rem] md:gap-x-3';

/** A typed price, or null when the field holds no positive number. */
function typedPrice(text: string): number | null {
    if (text.trim() === '') return null;
    const value = Number(text.replace(',', '.'));
    return Number.isFinite(value) && value > 0 ? value : null;
}

/**
 * «Ставки зарплати» — the list of hourly rates («Щ», decision 9).
 *
 * Until 16.10.2026 this card was two numbers, «Висока» and «Низька», one pair
 * for the whole plant, and the owner asked why a rate could not be added or
 * removed. Now each rate is a row: its amount today and since when, the next
 * amount if one is set for a later date, the posts on it and how many people
 * those posts hold. A post is moved to another rate in «Довідник посад».
 *
 * «Списати», not «Видалити»: days were priced by a rate, so it is retired and
 * can come back («Повернути»). The server refuses to retire a rate a post is
 * on, or the default, and its sentence is shown under the row as it came —
 * the row stays as it was, so the refusal is something to read, not a toast
 * that fades.
 *
 * Every form is inline under the row it changes; none of them is a dialog.
 */
export default function SalaryRatesPanel({
    onOpenPerson,
    canEdit = true,
}: SalaryRatesPanelProps = {}) {
    const toast = useToast();
    const queryClient = useQueryClient();

    const [editing, setEditing] = useState<Editing>(null);
    const [label, setLabel] = useState('');
    const [amount, setAmount] = useState('');
    const [validFrom, setValidFrom] = useState(todayKyivISO());
    /** The server's refusal, under the row it is about. */
    const [refusal, setRefusal] = useState<{ rateId: number; text: string } | null>(null);

    const { data, isLoading, isError, refetch } = useQuery({
        queryKey: directorKeys.payRates(),
        queryFn: directorApi.getPayRates,
    });

    const refresh = () => {
        // The person blocks sit under this prefix; the posts' Select shows the
        // amounts; every unpaid day may now be priced differently.
        void queryClient.invalidateQueries({ queryKey: directorKeys.payRates() });
        void queryClient.invalidateQueries({ queryKey: staffKeys.specializations() });
        void queryClient.invalidateQueries({ queryKey: directorKeys.allPayments });
    };

    const open = (next: Editing, row?: PayRateRow) => {
        setEditing(next);
        setRefusal(null);
        setLabel(next?.kind === 'rename' && row ? row.label : '');
        setAmount('');
        setValidFrom(todayKyivISO());
    };

    const done = (message: string) => {
        toast.success(message);
        setEditing(null);
        setRefusal(null);
        refresh();
    };
    const refuse = (rateId: number) => (error: Error) => {
        setRefusal({ rateId, text: error.message });
        // The list may be what is stale: a post moved elsewhere a minute ago.
        refresh();
    };

    const create = useMutation({
        mutationFn: (body: { label: string; amount: number; validFrom: string }) =>
            directorApi.createPayRate(body.label, body.amount, body.validFrom),
        onSuccess: (_res, body) =>
            done(
                `Ставку «${body.label}» додано: ${perHour(body.amount)} з ${formatFullDate(body.validFrom)}`,
            ),
        onError: (error: Error) => toast.error(error.message, 6000),
    });
    const rename = useMutation({
        mutationFn: (body: { row: PayRateRow; label: string }) =>
            directorApi.renamePayRate(body.row.id, body.label),
        onSuccess: (_res, body) =>
            done(`Ставку «${body.row.label}» перейменовано на «${body.label}»`),
        onError: (error: Error, body) => refuse(body.row.id)(error),
    });
    const setRateAmount = useMutation({
        mutationFn: (body: { row: PayRateRow; amount: number; validFrom: string }) =>
            directorApi.setPayRateAmount(body.row.id, body.amount, body.validFrom),
        onSuccess: (_res, body) =>
            done(
                `«${body.row.label}»: ${perHour(body.amount)} з ${formatFullDate(body.validFrom)}`,
            ),
        onError: (error: Error, body) => refuse(body.row.id)(error),
    });
    const withdraw = useMutation({
        mutationFn: (body: { row: PayRateRow; validFrom: string }) =>
            directorApi.withdrawPayRateAmount(body.row.id, body.validFrom),
        onSuccess: (_res, body) =>
            done(`«${body.row.label}»: суму з ${formatFullDate(body.validFrom)} скасовано`),
        onError: (error: Error, body) => refuse(body.row.id)(error),
    });
    const retire = useMutation({
        mutationFn: (row: PayRateRow) => directorApi.retirePayRate(row.id),
        onSuccess: (_res, row) => done(`Ставку «${row.label}» списано`),
        onError: (error: Error, row) => refuse(row.id)(error),
    });
    const restore = useMutation({
        mutationFn: (row: PayRateRow) => directorApi.restorePayRate(row.id),
        onSuccess: (_res, row) => done(`Ставку «${row.label}» повернуто`),
        onError: (error: Error, row) => refuse(row.id)(error),
    });
    const makeDefault = useMutation({
        mutationFn: (row: PayRateRow) => directorApi.makeDefaultPayRate(row.id),
        onSuccess: (_res, row) => done(`Типова ставка тепер «${row.label}»`),
        onError: (error: Error, row) => refuse(row.id)(error),
    });

    const busy =
        create.isPending ||
        rename.isPending ||
        setRateAmount.isPending ||
        withdraw.isPending ||
        retire.isPending ||
        restore.isPending ||
        makeDefault.isPending;
    /** A write in flight, or no right to write at all («БХ-2a»). */
    const shut = busy || !canEdit;

    const live = (data?.rates ?? []).filter((row) => row.retired_at === null);
    const retired = (data?.rates ?? []).filter((row) => row.retired_at !== null);
    const personal = data?.personal ?? [];
    const price = typedPrice(amount);

    const amountForm = (row: PayRateRow) => (
        <form
            className="flex flex-wrap items-end gap-2"
            onSubmit={(e) => {
                e.preventDefault();
                if (price === null || !validFrom) return;
                setRateAmount.mutate({ row, amount: price, validFrom });
            }}
        >
            <div className="w-36">
                <Input
                    label={`Сума, ${PER_HOUR}`}
                    inputSize="sm"
                    inputMode="decimal"
                    value={amount}
                    onChange={(e) => setAmount(e.target.value)}
                />
            </div>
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
                disabled={price === null || !validFrom}
                isLoading={setRateAmount.isPending}
            >
                Зберегти суму
            </Button>
            <Button type="button" variant="ghost" size="sm" onClick={() => setEditing(null)}>
                Скасувати
            </Button>
            <p className="basis-full text-xs text-ink-muted">
                Дата в минулому перерахує неоплачені дні з неї; оплачені дні й готові відомості не
                зміняться.
            </p>
        </form>
    );

    const renameForm = (row: PayRateRow) => (
        <form
            className="flex flex-wrap items-end gap-2"
            onSubmit={(e) => {
                e.preventDefault();
                const name = label.trim();
                if (!name) return;
                rename.mutate({ row, label: name });
            }}
        >
            <div className="w-56">
                <Input
                    label="Нова назва"
                    inputSize="sm"
                    maxLength={60}
                    value={label}
                    onChange={(e) => setLabel(e.target.value)}
                />
            </div>
            <Button
                type="submit"
                size="sm"
                disabled={!label.trim() || label.trim() === row.label}
                isLoading={rename.isPending}
            >
                Перейменувати
            </Button>
            <Button type="button" variant="ghost" size="sm" onClick={() => setEditing(null)}>
                Скасувати
            </Button>
        </form>
    );

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Wallet size={16} aria-hidden="true" />
                        Ставки зарплати
                    </span>
                }
                subtitle="Кожна посада платиться за своєю ставкою зі списку; кожен день - за сумою, що діяла того дня"
            />
            {isLoading ? (
                <Skeleton lines={3} className="h-24" />
            ) : isError || !data ? (
                <p className="text-sm text-danger">
                    Ставки не завантажено - немає зв'язку із сервером.{' '}
                    <button type="button" className="underline" onClick={() => void refetch()}>
                        Спробувати ще раз
                    </button>
                </p>
            ) : (
                <div className="flex flex-col gap-5">
                    {!canEdit && (
                        <p className="m-0 text-xs text-ink-muted">{RATES_LOCKED_REASON}</p>
                    )}
                    {live.length === 0 ? (
                        <p className="text-sm text-ink-muted">
                            У списку немає жодної діючої ставки - додайте першу нижче.
                        </p>
                    ) : (
                        // A card per rate on a phone, a table's columns from
                        // md: — five columns did not fit 375 px without a
                        // sideways scroll that hid «Списати» and the posts.
                        <div className="flex flex-col">
                            <div
                                aria-hidden="true"
                                className={`hidden border-b border-line py-2 text-xs font-semibold text-ink-muted md:grid ${RATE_COLUMNS}`}
                            >
                                <span>Назва</span>
                                <span>Зараз, {PER_HOUR}</span>
                                <span>Діє з</span>
                                <span>Посади</span>
                                <span className="text-right">Людей</span>
                            </div>
                            <ul className="flex flex-col">
                                {live.map((row) => (
                                    <li key={row.id} className="border-b border-line py-2">
                                        <div
                                            className={`grid grid-cols-2 gap-x-3 gap-y-1 text-sm md:items-start ${RATE_COLUMNS}`}
                                        >
                                            <div className="col-span-2 font-semibold md:col-span-1">
                                                {row.label}
                                                {row.is_default && (
                                                    <span className="ml-2 text-xs font-normal text-ink-muted">
                                                        типова
                                                    </span>
                                                )}
                                            </div>
                                            <div>
                                                <span className="block text-xs text-ink-muted md:hidden">
                                                    Зараз
                                                </span>
                                                <span className="font-semibold">
                                                    {row.amount_now === null
                                                        ? '-'
                                                        : perHour(row.amount_now)}
                                                </span>
                                                {row.next && (
                                                    <span className="block text-xs text-ink">
                                                        з {formatFullDate(row.next.valid_from)} -{' '}
                                                        {perHour(row.next.amount)}{' '}
                                                        <button
                                                            type="button"
                                                            className="text-ink-muted underline"
                                                            aria-label={`Скасувати суму ${perHour(row.next.amount)} з ${formatFullDate(row.next.valid_from)}`}
                                                            disabled={shut}
                                                            onClick={() =>
                                                                withdraw.mutate({
                                                                    row,
                                                                    validFrom:
                                                                        row.next?.valid_from ?? '',
                                                                })
                                                            }
                                                        >
                                                            скасувати
                                                        </button>
                                                    </span>
                                                )}
                                            </div>
                                            <div>
                                                <span className="block text-xs text-ink-muted md:hidden">
                                                    Діє з
                                                </span>
                                                <span className="whitespace-nowrap">
                                                    {row.valid_from_now
                                                        ? formatFullDate(row.valid_from_now)
                                                        : '-'}
                                                </span>
                                            </div>
                                            <div className="min-w-0">
                                                <span className="block text-xs text-ink-muted md:hidden">
                                                    Посади
                                                </span>
                                                <span className="break-words">
                                                    {row.posts.length > 0
                                                        ? row.posts.map((p) => p.label).join(', ')
                                                        : '-'}
                                                </span>
                                            </div>
                                            <div className="md:text-right">
                                                <span className="block text-xs text-ink-muted md:hidden">
                                                    Людей
                                                </span>
                                                <span>{row.people}</span>
                                            </div>
                                        </div>
                                        <div className="mt-2">
                                            {editing?.kind === 'amount' &&
                                            editing.rateId === row.id ? (
                                                amountForm(row)
                                            ) : editing?.kind === 'rename' &&
                                              editing.rateId === row.id ? (
                                                renameForm(row)
                                            ) : (
                                                <div className="flex flex-wrap gap-2">
                                                    <Button
                                                        variant="secondary"
                                                        size="sm"
                                                        disabled={shut}
                                                        onClick={() =>
                                                            open({
                                                                kind: 'amount',
                                                                rateId: row.id,
                                                            })
                                                        }
                                                    >
                                                        Змінити суму
                                                    </Button>
                                                    <Button
                                                        variant="ghost"
                                                        size="sm"
                                                        disabled={shut}
                                                        onClick={() =>
                                                            open(
                                                                {
                                                                    kind: 'rename',
                                                                    rateId: row.id,
                                                                },
                                                                row,
                                                            )
                                                        }
                                                    >
                                                        Перейменувати
                                                    </Button>
                                                    {!row.is_default && (
                                                        <Button
                                                            variant="ghost"
                                                            size="sm"
                                                            disabled={shut}
                                                            onClick={() => makeDefault.mutate(row)}
                                                        >
                                                            Зробити типовою
                                                        </Button>
                                                    )}
                                                    <Button
                                                        variant="outline"
                                                        size="sm"
                                                        disabled={shut}
                                                        onClick={() => retire.mutate(row)}
                                                    >
                                                        Списати
                                                    </Button>
                                                </div>
                                            )}
                                            {refusal?.rateId === row.id && (
                                                <p
                                                    role="alert"
                                                    className="mt-2 text-xs font-semibold text-danger"
                                                >
                                                    {refusal.text}
                                                </p>
                                            )}
                                        </div>
                                    </li>
                                ))}
                            </ul>
                        </div>
                    )}

                    {editing?.kind === 'add' ? (
                        <form
                            className="flex flex-wrap items-end gap-2"
                            onSubmit={(e) => {
                                e.preventDefault();
                                const name = label.trim();
                                if (!name || price === null || !validFrom) return;
                                create.mutate({ label: name, amount: price, validFrom });
                            }}
                        >
                            <div className="w-56">
                                <Input
                                    label="Назва ставки"
                                    inputSize="sm"
                                    maxLength={60}
                                    placeholder="Напр. «Нічна»"
                                    value={label}
                                    onChange={(e) => setLabel(e.target.value)}
                                />
                            </div>
                            <div className="w-36">
                                <Input
                                    label={`Сума, ${PER_HOUR}`}
                                    inputSize="sm"
                                    inputMode="decimal"
                                    value={amount}
                                    onChange={(e) => setAmount(e.target.value)}
                                />
                            </div>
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
                                disabled={!label.trim() || price === null || !validFrom}
                                isLoading={create.isPending}
                            >
                                Додати ставку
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
                    ) : (
                        <div>
                            <Button
                                variant="secondary"
                                size="sm"
                                disabled={shut}
                                onClick={() => open({ kind: 'add' })}
                            >
                                Додати ставку
                            </Button>
                        </div>
                    )}

                    {retired.length > 0 && (
                        <details className="text-sm">
                            <summary className="cursor-pointer text-ink-muted">
                                Списані ставки ({retired.length})
                            </summary>
                            <ul className="mt-2 flex flex-col gap-2">
                                {retired.map((row) => (
                                    <li key={row.id} className="flex flex-wrap items-center gap-2">
                                        <span>
                                            {row.label}
                                            {row.amount_now !== null
                                                ? ` - ${perHour(row.amount_now)}`
                                                : ''}
                                        </span>
                                        <Button
                                            variant="ghost"
                                            size="sm"
                                            disabled={shut}
                                            onClick={() => restore.mutate(row)}
                                        >
                                            Повернути
                                        </Button>
                                        {refusal?.rateId === row.id && (
                                            <span
                                                role="alert"
                                                className="basis-full text-xs font-semibold text-danger"
                                            >
                                                {refusal.text}
                                            </span>
                                        )}
                                    </li>
                                ))}
                            </ul>
                        </details>
                    )}

                    <div className="border-t border-line pt-4">
                        <span className="overline">Особисті ставки зараз</span>
                        {personal.length === 0 ? (
                            <p className="mt-2 text-sm text-ink-muted">
                                Ні в кого немає особистої ставки - усі платяться за ставкою посади.
                                Особисту задають на картці людини, вкладка «Оплати».
                            </p>
                        ) : (
                            <ul className="mt-2 flex flex-col gap-1 text-sm">
                                {personal.map((entry) => (
                                    <li
                                        key={entry.worker_id}
                                        className="flex flex-wrap justify-between gap-2"
                                    >
                                        {onOpenPerson ? (
                                            <button
                                                type="button"
                                                className="text-left font-semibold underline"
                                                onClick={() =>
                                                    onOpenPerson({
                                                        id: entry.worker_id,
                                                        name: entry.full_name,
                                                    })
                                                }
                                            >
                                                {entry.full_name}
                                            </button>
                                        ) : (
                                            <span className="font-semibold">{entry.full_name}</span>
                                        )}
                                        <span>
                                            {perHour(entry.amount)} з{' '}
                                            {formatFullDate(entry.valid_from)}
                                        </span>
                                    </li>
                                ))}
                            </ul>
                        )}
                    </div>
                </div>
            )}
        </Card>
    );
}
