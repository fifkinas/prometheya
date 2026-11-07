import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Banknote, Loader2 } from 'lucide-react';

import { premiumApi, type PremiumReceipt } from '@/api/premium.api';
import { directorKeys } from '@/api/queryKeys';
import { Badge, Button, EmptyState, Input, Modal, useConfirm, useToast } from '@/components/ui';
import { dayMonth, hours } from '@/features/control-panel/sections/payments/payments.utils';
import {
    dayPercentText,
    footerLine,
    moneyOf,
    payLabel,
    receiptHead,
    receiptStatus,
    signedOf,
} from '@/features/control-panel/sections/payments/premiumWords';
import { daysBeforeISO, todayKyivISO } from '@/lib/date';
import { UAH } from '@/lib/money';

const VOID_REASON_SHORT = 'Напишіть причину анулювання — щонайменше 3 символи';

interface PremiumPersonProps {
    workerId: number;
}

/**
 * One person's premium («ПР-2», P-85): the open period day by day, what it
 * pays, the button, and the receipts.
 *
 * The period's first day is the system's — the day after the last receipt,
 * «Премія діє з» or the norm balance's reset — so the only date here is «по»,
 * yesterday by default and never later. Every figure is the server's; the
 * payout sends the amount the page shows, and the server refuses it with the
 * new figure if the period moved in between.
 *
 * The same component in «Оплати → Премії» and in the person's «Оплати» tab.
 */
export default function PremiumPerson({ workerId }: PremiumPersonProps) {
    const yesterday = daysBeforeISO(todayKyivISO(), 1);
    const [end, setEnd] = useState(yesterday);
    const [voiding, setVoiding] = useState<PremiumReceipt | null>(null);
    const [reason, setReason] = useState('');
    const [voidError, setVoidError] = useState<string | null>(null);
    const confirm = useConfirm();
    const toast = useToast();
    const queryClient = useQueryClient();

    const query = useQuery({
        queryKey: directorKeys.premiumPerson(workerId, end),
        queryFn: () => premiumApi.getPerson(workerId, end),
    });

    const refresh = () => {
        void queryClient.invalidateQueries({ queryKey: directorKeys.allPremiums });
    };

    const pay = useMutation({
        mutationFn: (amount: string) => premiumApi.pay(workerId, end, amount),
        onSuccess: (receipt) =>
            toast.success(
                `Виплачено премію за ${receipt.span}: ${moneyOf(receipt.amount)} (${receipt.days_count} дн.)`,
            ),
        onError: (error: Error) => toast.error(error.message),
        // On a refusal too: «сума змінилась» means the page is what is stale.
        onSettled: refresh,
    });

    const annul = useMutation({
        mutationFn: (args: { payoutId: number; reason: string }) =>
            premiumApi.void(args.payoutId, args.reason),
        onSuccess: (receipt) => {
            // Closed only on success (invariant 29): a refused void keeps the
            // reason typed and says why under it.
            setVoiding(null);
            setReason('');
            toast.success(`Премію за ${receipt.span} анульовано, її дні повернулись у період`);
        },
        onError: (error: Error) => setVoidError(error.message),
        onSettled: refresh,
    });

    if (query.isLoading) {
        return (
            <div className="flex items-center justify-center gap-2 py-8 text-ink-muted">
                <Loader2 size={16} aria-hidden="true" className="animate-spin" />
                Рахуємо премію…
            </div>
        );
    }
    if (query.isError || !query.data) {
        return (
            <EmptyState
                title="Не вдалося порахувати премію"
                description={query.error?.message || "Немає зв'язку із сервером."}
                action={
                    <Button variant="secondary" onClick={() => void query.refetch()}>
                        Спробувати ще раз
                    </Button>
                }
            />
        );
    }

    const { worker, settings, period, receipts } = query.data;
    const ownLocked = worker.own_hours_locked === true;
    const footer = footerLine(period);
    const latestLive = receipts.find((receipt) => receipt.live) ?? null;
    const disabledReason = ownLocked ? 'Власну премію виплачує керівник.' : period.reason;

    const settle = async () => {
        if (!period.payable || period.amount === null || ownLocked) return;
        const ok = await confirm({
            title: `${payLabel(period)}?`,
            message: (
                <span>
                    {worker.full_name}, період {period.span}. Суму порахує сервер; якщо дні
                    змінились, виплату буде відхилено з новою сумою.
                </span>
            ),
            confirmLabel: 'Виплатити',
        });
        if (ok) pay.mutate(period.amount);
    };

    const startVoid = (receipt: PremiumReceipt) => {
        setVoiding(receipt);
        setReason('');
        setVoidError(null);
    };
    const submitVoid = () => {
        if (!voiding) return;
        if (reason.trim().length < 3) {
            setVoidError(VOID_REASON_SHORT);
            return;
        }
        setVoidError(null);
        annul.mutate({ payoutId: voiding.id, reason: reason.trim() });
    };

    const voidModal = voiding && (
        <Modal
            isOpen
            onClose={() => setVoiding(null)}
            size="sm"
            title={`Анулювати премію за ${voiding.span}?`}
            description="Квитанція залишиться в списку з позначкою «анульовано», а її дні повернуться в період."
            footer={
                <Button
                    variant="danger"
                    className="w-full"
                    onClick={submitVoid}
                    isLoading={annul.isPending}
                >
                    Анулювати премію
                </Button>
            }
        >
            <Input
                label="Причина"
                value={reason}
                maxLength={200}
                onChange={(e) => {
                    setReason(e.target.value);
                    setVoidError(null);
                }}
                error={voidError ?? undefined}
            />
        </Modal>
    );

    if (!settings.enabled) {
        return (
            <div className="flex flex-col gap-3">
                <p className="m-0 text-sm text-ink-muted">{settings.off_text}</p>
                <Receipts receipts={receipts} latestLive={latestLive} onVoid={startVoid} />
                {voidModal}
            </div>
        );
    }

    return (
        <div className="flex flex-col gap-4">
            <div className="flex flex-wrap items-end justify-between gap-3">
                <p className="m-0 text-sm text-ink-muted">
                    {period.start
                        ? `Період з ${dayMonth(period.start)} — після останньої премії, дати «Премія діє з» або скидання балансу`
                        : settings.off_text}
                </p>
                <Input
                    label="По"
                    inputSize="sm"
                    type="date"
                    value={end}
                    max={yesterday}
                    onChange={(e) => {
                        if (e.target.value) setEnd(e.target.value);
                    }}
                />
            </div>

            {period.days.length === 0 ? (
                <p className="m-0 text-sm text-ink-muted">У періоді ще немає днів з виробітком.</p>
            ) : (
                <div className="overflow-x-auto rounded-lg border border-line">
                    <table className="tnum w-full text-sm">
                        <thead className="text-left text-xs text-ink-muted">
                            <tr className="border-b border-line">
                                <th scope="col" className="px-3 py-2 font-medium">
                                    День
                                </th>
                                <th scope="col" className="px-3 py-2 text-right font-medium">
                                    %
                                </th>
                                <th scope="col" className="px-3 py-2 text-right font-medium">
                                    Год
                                </th>
                                <th scope="col" className="px-3 py-2 text-right font-medium">
                                    Ставка
                                </th>
                                <th scope="col" className="px-3 py-2 text-right font-medium">
                                    {`Δ, ${UAH}`}
                                </th>
                                <th scope="col" className="px-3 py-2 font-medium">
                                    <span className="sr-only">Примітка</span>
                                </th>
                            </tr>
                        </thead>
                        <tbody>
                            {period.days.map((day) => (
                                <tr key={day.date} className="border-b border-line last:border-0">
                                    <td className="px-3 py-1.5 whitespace-nowrap">
                                        {dayMonth(day.date)}
                                    </td>
                                    <td className="px-3 py-1.5 text-right whitespace-nowrap">
                                        {dayPercentText(day)}
                                    </td>
                                    <td className="px-3 py-1.5 text-right whitespace-nowrap">
                                        {day.hours === null ? '—' : hours(Number(day.hours))}
                                    </td>
                                    <td className="px-3 py-1.5 text-right whitespace-nowrap">
                                        {day.rate === null ? '—' : moneyOf(day.rate)}
                                    </td>
                                    <td className="px-3 py-1.5 text-right font-semibold whitespace-nowrap">
                                        {day.delta === null ? '—' : signedOf(day.delta)}
                                    </td>
                                    <td className="px-3 py-1.5 text-xs text-ink-muted">
                                        {day.note ?? ''}
                                    </td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>
            )}

            {footer && <p className="m-0 font-semibold text-ink">{footer}</p>}

            <div className="flex flex-col gap-1">
                <Button
                    variant="success"
                    onClick={() => void settle()}
                    disabled={!period.payable || ownLocked}
                    isLoading={pay.isPending}
                    className="self-start"
                >
                    <Banknote size={16} aria-hidden="true" />
                    {payLabel(period)}
                </Button>
                {disabledReason && (
                    <p className="m-0 text-sm text-ink-muted" data-testid="premium-reason">
                        {disabledReason}
                    </p>
                )}
            </div>

            <Receipts receipts={receipts} latestLive={latestLive} onVoid={startVoid} />

            {voidModal}
        </div>
    );
}

interface ReceiptsProps {
    receipts: PremiumReceipt[];
    /** The one receipt «Анулювати» is offered on: the person's newest live one. */
    latestLive: PremiumReceipt | null;
    onVoid: (receipt: PremiumReceipt) => void;
}

/**
 * The person's receipts, newest first, voided ones kept and marked. Only the
 * newest live one can be voided: the next period starts the day after it, so
 * a receipt voided in the middle could never be settled again.
 */
function Receipts({ receipts, latestLive, onVoid }: ReceiptsProps) {
    if (receipts.length === 0) return null;
    return (
        <div className="flex flex-col gap-2">
            <h3 className="m-0 text-sm font-semibold text-ink">Виплачені премії</h3>
            <ul className="m-0 flex list-none flex-col gap-2 p-0">
                {receipts.map((receipt) => (
                    <li
                        key={receipt.id}
                        className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-line px-3 py-2 text-sm"
                    >
                        <span className="flex min-w-0 flex-col">
                            <span className={receipt.live ? 'font-semibold' : 'line-through'}>
                                {receiptHead(receipt)}
                            </span>
                            <span className="text-xs text-ink-muted">{receiptStatus(receipt)}</span>
                        </span>
                        {!receipt.live && <Badge tone="neutral">анульовано</Badge>}
                        {latestLive?.id === receipt.id && (
                            <Button variant="ghost" size="sm" onClick={() => onVoid(receipt)}>
                                Анулювати
                            </Button>
                        )}
                    </li>
                ))}
            </ul>
        </div>
    );
}
