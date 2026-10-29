import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Boxes } from 'lucide-react';

import { productionApi } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import BatteryName from '@/components/BatteryName';
import { Button, Card, CardHeader, Skeleton, useToast } from '@/components/ui';
import { useActiveBatteriesQuery } from '@/features/foreman/api/foremanQueries';
import { stationErrorText } from '@/features/stations/stationErrors';

/**
 * The article the assembly station prints for when nobody picks one («З-8»).
 *
 * `PUT /current-battery` had no caller: the plan names the setting and the
 * station reads it, but no screen wrote it. The list is the foreman's own
 * «active cards» route — the cards a shift may record against, which is the
 * right set for what the floor is making; a card taken out of production is
 * refused by the server anyway.
 *
 * Clearing is reversible and asks nothing: the assembly station simply asks
 * for an article before each print until one is set again.
 */
export default function CurrentBatteryCard() {
    const queryClient = useQueryClient();
    const toast = useToast();
    // Null while untouched, so the Select follows the server's value — a
    // choice made on another screen shows up here without a reload.
    const [choice, setChoice] = useState<string | null>(null);
    const [failure, setFailure] = useState<string | null>(null);

    const settings = useQuery({
        queryKey: productionKeys.settings(),
        queryFn: () => productionApi.getSettings(),
    });
    const batteries = useActiveBatteriesQuery();

    const current = settings.data?.current_battery ?? null;
    const value = choice ?? (current ? String(current.id) : '');

    const set = useMutation({
        mutationFn: (batteryId: number | null) => productionApi.setCurrentBattery(batteryId),
        onSuccess: (result) => {
            queryClient.setQueryData(productionKeys.settings(), result);
            setChoice(null);
            setFailure(null);
            // The backend journal's own two sentences.
            toast.success(
                result.current_battery
                    ? `Поточний виріб: «${result.current_battery.name}»`
                    : 'Поточний виріб знято',
            );
        },
        onError: (err) => setFailure(stationErrorText(err)),
        onSettled: () => queryClient.invalidateQueries({ queryKey: productionKeys.all }),
    });

    const options = (batteries.data ?? []).map((battery) => ({
        value: battery.id,
        label: battery.name,
        color: battery.color ?? null,
    }));
    // A current card that has since left the active list still has to be
    // nameable in the list, or the field would silently show «не вибрано».
    if (current && !options.some((option) => option.value === String(current.id))) {
        options.unshift({
            value: String(current.id),
            label: current.name,
            color: current.color ?? null,
        });
    }

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Boxes size={16} aria-hidden="true" />
                        Поточний виріб
                    </span>
                }
                subtitle={
                    current
                        ? `Зараз: «${current.display_name ?? current.name}». Станція збірки друкує для нього, якщо виріб не вибрали вручну.`
                        : 'Поточний виріб не вибрано. Станція збірки питатиме виріб перед кожним друком.'
                }
            />

            {failure && (
                <p role="alert" className="mb-3 text-sm font-semibold text-danger">
                    {failure}
                </p>
            )}

            {settings.isPending || batteries.isPending ? (
                <Skeleton lines={2} />
            ) : settings.isError || batteries.isError ? (
                <p role="alert" className="text-sm text-danger">
                    {stationErrorText(settings.error ?? batteries.error)}
                </p>
            ) : (
                <div className="flex flex-col gap-3">
                    {current && (
                        <div className="flex flex-wrap items-center gap-2 text-sm text-ink-muted">
                            Зараз:
                            <BatteryName name={current.name} color={current.color} variant="pill" />
                        </div>
                    )}
                    {/* «Ж-8»: a list rather than a native select, because an
                        <option> cannot carry the card's colour — and the colour
                        is how EVE and Samsung are told apart at a glance. */}
                    <div
                        role="radiogroup"
                        aria-label="Виріб"
                        className="flex max-h-64 flex-col overflow-y-auto rounded-md border border-line"
                    >
                        {options.map((option) => (
                            <button
                                key={option.value}
                                type="button"
                                role="radio"
                                aria-checked={value === option.value}
                                onClick={() => setChoice(option.value)}
                                className={`flex min-h-[40px] items-center border-b border-line px-3 text-left text-sm last:border-b-0 ${
                                    value === option.value
                                        ? 'bg-surface-hover font-semibold text-ink'
                                        : 'text-ink hover:bg-surface-hover'
                                }`}
                            >
                                <BatteryName name={option.label} color={option.color} />
                            </button>
                        ))}
                    </div>
                    <div className="flex flex-col gap-3 sm:flex-row">
                        <Button
                            size="sm"
                            variant="primary"
                            isLoading={set.isPending && set.variables !== null}
                            disabled={value === '' || value === String(current?.id ?? '')}
                            onClick={() => set.mutate(Number(value))}
                        >
                            Зробити поточним
                        </Button>
                        <Button
                            size="sm"
                            variant="ghost"
                            isLoading={set.isPending && set.variables === null}
                            disabled={current === null}
                            onClick={() => set.mutate(null)}
                        >
                            Зняти поточний виріб
                        </Button>
                    </div>
                </div>
            )}
        </Card>
    );
}
