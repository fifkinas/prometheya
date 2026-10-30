import { useId, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import { productionChartsApi } from '@/api/productionCharts.api';
import { productionKeys } from '@/api/queryKeys';
import { Button, Input, Modal, useToast } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';
import { daysBeforeISO, formatFullDate, todayKyivISO } from '@/lib/date';

/** The server's bounds, `RESET_REASON_MIN` / `RESET_REASON_MAX` in norm_balance. */
export const RESET_REASON_MIN = 3;
export const RESET_REASON_MAX = 200;

/** The reason as the server will store it: whitespace collapsed, ends trimmed. */
const cleanReason = (text: string) => text.trim().replace(/\s+/g, ' ');

interface ResetNormBalanceModalProps {
    workerId: number;
    onClose: () => void;
}

/**
 * «Скинути баланс з дати…» («КЯ-12»): a dated row, never an edit.
 *
 * The date is the first day that counts again — tomorrow by default, which
 * starts the person from zero; the server refuses anything later. A wrong
 * reset is undone by a newer one with an earlier date, so nothing here
 * deletes. The dialog closes only on the server's yes; a refusal stays in
 * the dialog in the server's own words (invariant 29).
 */
export default function ResetNormBalanceModal({ workerId, onClose }: ResetNormBalanceModalProps) {
    const ids = { reason: useId(), count: useId() };
    const queryClient = useQueryClient();
    const toast = useToast();
    const tomorrow = daysBeforeISO(todayKyivISO(), -1);
    const [resetFrom, setResetFrom] = useState(tomorrow);
    const [reason, setReason] = useState('');

    const save = useMutation({
        mutationFn: () =>
            productionChartsApi.resetNormBalance(workerId, resetFrom, cleanReason(reason)),
        onSuccess: () => {
            toast.success(
                `Баланс норми скинуто: рахується з ${formatFullDate(resetFrom)}. Запис у журналі.`,
            );
            void queryClient.invalidateQueries({ queryKey: productionKeys.normBalance() });
            onClose();
        },
    });

    const length = cleanReason(reason).length;
    const reasonOk = length >= RESET_REASON_MIN && length <= RESET_REASON_MAX;
    const dateOk = resetFrom !== '' && resetFrom <= tomorrow;

    return (
        <Modal
            isOpen
            onClose={onClose}
            size="md"
            title="Скинути баланс з дати"
            description="Дні до цієї дати перестануть рахуватися в балансі і залишаться в списку як «до скидання». Оплачених днів це не стосується."
            footer={
                <div className="flex justify-end gap-2">
                    <Button variant="ghost" onClick={onClose}>
                        Скасувати
                    </Button>
                    <Button
                        disabled={!reasonOk || !dateOk}
                        isLoading={save.isPending}
                        onClick={() => save.mutate()}
                    >
                        Скинути баланс
                    </Button>
                </div>
            }
        >
            <div className="flex flex-col gap-3">
                <div className="w-44">
                    <Input
                        type="date"
                        label="Рахувати з"
                        value={resetFrom}
                        max={tomorrow}
                        onChange={(event) => setResetFrom(event.target.value)}
                    />
                </div>
                <div className="flex flex-col gap-1">
                    <label htmlFor={ids.reason} className="text-sm font-semibold text-ink">
                        Причина
                    </label>
                    <textarea
                        id={ids.reason}
                        aria-describedby={ids.count}
                        value={reason}
                        onChange={(e) => setReason(e.target.value)}
                        rows={2}
                        maxLength={RESET_REASON_MAX + 50}
                        placeholder="Наприклад: розмова з бригадиром, борг відпрацьовано"
                        className="w-full resize-y rounded-md border border-line bg-surface-raised/50 px-4 py-3 text-base text-ink outline-none transition-colors focus:border-accent"
                    />
                    <p
                        id={ids.count}
                        className={`tnum m-0 text-xs ${length > RESET_REASON_MAX ? 'text-danger' : 'text-ink-muted'}`}
                    >
                        {length < RESET_REASON_MIN
                            ? `${length} / ${RESET_REASON_MAX} · щонайменше ${RESET_REASON_MIN} символи`
                            : `${length} / ${RESET_REASON_MAX}`}
                    </p>
                </div>
                <p className="m-0 text-sm text-ink-muted">
                    Помилилися з датою — скиньте ще раз з ранішої дати: рахується останнє скидання.
                </p>
                {save.isError && (
                    <p role="alert" className="m-0 text-sm text-danger">
                        {stationErrorText(save.error)}
                    </p>
                )}
            </div>
        </Modal>
    );
}
