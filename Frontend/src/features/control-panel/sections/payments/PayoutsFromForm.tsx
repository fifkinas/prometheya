import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import { directorApi } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { Button, Card, DateField, useToast } from '@/components/ui';
import { RATES_LOCKED_REASON } from '@/features/control-panel/sections/payments/payments.utils';
import { formatFullDate } from '@/lib/date';

interface PayoutsFromFormProps {
    /** The stored «Виплати ведуться з», ISO; null — none, and no debt is counted. */
    payoutsFrom: string | null;
    /**
     * manage_pay_rates («БХ-2a»): the right the PUT asks for. Without it the
     * field and the button are drawn disabled with the reason beside them —
     * the accountant sees the date she pays from and cannot move it.
     */
    canSave: boolean;
}

/** The sentence that stands where «Борг заводу» would, while no date is named. */
export const NO_DEBT_SENTENCE =
    'Борг не рахується: виплати в системі не ведуться. Вкажіть дату, з якої вносите кожну виплату, - борг рахуватиметься з неї.';

/**
 * «Виплати ведуться з» («БХ-5», plan P-131): the date the plant's debt is
 * counted from. The plant pays cash outside the system, so «a worked day with
 * no receipt» is a debt only from the day somebody starts entering every
 * payout — and until a date is named no screen claims one.
 *
 * It sits on «Оплати» itself, where the tile would be: the empty state carries
 * its own repair. With a date the tile is back and the field stays above it.
 * A save refetches the grid (the whole payments branch: the person pages and
 * the grid all count from this date) and the toast names what changed; a
 * refusal is the server's own sentence, under the field (invariant 29).
 */
export default function PayoutsFromForm({ payoutsFrom, canSave }: PayoutsFromFormProps) {
    const [from, setFrom] = useState(payoutsFrom ?? '');
    const [refusal, setRefusal] = useState<string | null>(null);
    const toast = useToast();
    const queryClient = useQueryClient();
    const changed = (from || null) !== payoutsFrom;

    const save = useMutation({
        mutationFn: () => directorApi.savePayoutsFrom(from || null),
        onSuccess: (saved) => {
            setRefusal(null);
            setFrom(saved.payouts_from ?? '');
            toast.success(
                saved.payouts_from
                    ? `Борг рахується з ${formatFullDate(saved.payouts_from)}`
                    : 'Дату прибрано - борг не рахується',
            );
            void queryClient.invalidateQueries({ queryKey: directorKeys.allPayments });
        },
        onError: (error: Error) => setRefusal(error.message),
    });

    return (
        <Card>
            <div className="flex flex-col gap-3">
                {payoutsFrom === null && <p className="m-0 text-sm">{NO_DEBT_SENTENCE}</p>}
                <form
                    className="flex flex-wrap items-end gap-3"
                    onSubmit={(e) => {
                        e.preventDefault();
                        if (canSave && changed) save.mutate();
                    }}
                >
                    <div className="w-56">
                        <DateField
                            label="Виплати ведуться з"
                            value={from}
                            onChange={(iso) => setFrom(iso ?? '')}
                            disabled={!canSave}
                            hint={
                                from
                                    ? 'Дні до цієї дати боргом не вважаються'
                                    : 'Порожньо - борг не рахується'
                            }
                        />
                    </div>
                    <Button
                        type="submit"
                        variant="secondary"
                        size="sm"
                        disabled={!canSave || !changed}
                        isLoading={save.isPending}
                    >
                        Зберегти дату
                    </Button>
                </form>
                {!canSave && <p className="m-0 text-xs text-ink-muted">{RATES_LOCKED_REASON}</p>}
                {refusal && (
                    <p role="alert" className="m-0 text-sm text-danger">
                        {refusal}
                    </p>
                )}
            </div>
        </Card>
    );
}
