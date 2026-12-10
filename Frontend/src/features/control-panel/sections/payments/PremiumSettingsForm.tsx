import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import { premiumApi, type PremiumSettings } from '@/api/premium.api';
import { directorKeys } from '@/api/queryKeys';
import { Button, DateField, Input, useToast } from '@/components/ui';
import {
    COEFFICIENT_INVALID,
    THRESHOLD_INVALID,
    comma,
    readCoefficient,
    readThreshold,
} from '@/features/control-panel/sections/payments/premiumWords';
import { RATES_LOCKED_REASON } from '@/features/control-panel/sections/payments/payments.utils';
import { formatFullDate } from '@/lib/date';

interface PremiumSettingsFormProps {
    settings: PremiumSettings;
    /**
     * manage_pay_rates («БХ-2a»): the right the PUT asks for. Without it the
     * three fields and the button are drawn disabled, the reason beside them.
     */
    canEdit: boolean;
}

/**
 * The premium's three numbers: the coefficient, «Премія від» and the date.
 * The date («Премія діє з») is the switch — empty is off, and nothing is paid
 * while it is — so it is a field like the others and not a toggle: a toggle
 * would put a premium on days whose salary was handed over under the old
 * regime.
 *
 * The form says the server's own sentences before it asks; the server checks
 * again and journals «було → стало».
 */
export default function PremiumSettingsForm({ settings, canEdit }: PremiumSettingsFormProps) {
    const [coefficient, setCoefficient] = useState(comma(settings.coefficient));
    const [threshold, setThreshold] = useState(String(settings.threshold));
    const [from, setFrom] = useState(settings.premium_from ?? '');
    const [refusal, setRefusal] = useState<string | null>(null);
    const toast = useToast();
    const queryClient = useQueryClient();

    const readC = readCoefficient(coefficient);
    const readT = readThreshold(threshold);
    const changed =
        readC !== settings.coefficient ||
        readT !== settings.threshold ||
        (from || null) !== settings.premium_from;

    const save = useMutation({
        mutationFn: () =>
            premiumApi.putSettings({
                coefficient: readC ?? '',
                threshold: readT ?? 0,
                premium_from: from || null,
            }),
        onSuccess: (saved) => {
            setRefusal(null);
            const switchText = saved.premium_from
                ? `діє з ${formatFullDate(saved.premium_from)}`
                : 'премію вимкнено';
            toast.success(
                `Премію збережено: коефіцієнт ${comma(saved.coefficient)}, від ${saved.threshold} %, ${switchText}`,
            );
        },
        onError: (error: Error) => setRefusal(error.message),
        onSettled: () => {
            void queryClient.invalidateQueries({ queryKey: directorKeys.allPremiums });
        },
    });

    return (
        <form
            className="flex flex-col gap-3"
            aria-label="Налаштування премії"
            onSubmit={(e) => {
                e.preventDefault();
                if (canEdit && readC !== null && readT !== null && changed) save.mutate();
            }}
        >
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <Input
                    label="Коефіцієнт премії"
                    inputMode="decimal"
                    value={coefficient}
                    onChange={(e) => setCoefficient(e.target.value)}
                    disabled={!canEdit}
                    error={readC === null ? COEFFICIENT_INVALID : undefined}
                />
                <Input
                    label="Премія від, % норми"
                    inputMode="numeric"
                    value={threshold}
                    onChange={(e) => setThreshold(e.target.value)}
                    disabled={!canEdit}
                    error={readT === null ? THRESHOLD_INVALID : undefined}
                />
                <DateField
                    label="Премія діє з"
                    value={from}
                    onChange={(iso) => setFrom(iso ?? '')}
                    disabled={!canEdit}
                    hint={from ? 'Дні до цієї дати премії не дають' : 'Порожньо — премію вимкнено'}
                />
            </div>
            {refusal && (
                <p role="alert" className="m-0 text-sm text-danger">
                    {refusal}
                </p>
            )}
            <Button
                type="submit"
                variant="secondary"
                size="sm"
                className="self-start"
                disabled={!canEdit || !changed || readC === null || readT === null}
                isLoading={save.isPending}
            >
                Зберегти налаштування премії
            </Button>
            {!canEdit && <p className="m-0 text-xs text-ink-muted">{RATES_LOCKED_REASON}</p>}
        </form>
    );
}
