import { useState, type SyntheticEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { productionApi } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Button, Input, useToast } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';
import { idleText } from './idle';

/**
 * «Поріг простою»: after how long without a scan the foremen are told («Р-18»).
 *
 * One number for the plant, stored beside the current battery. The field
 * starts from the stored value and is saved by its own button; the server's
 * sentence for a value outside 15…480 is shown under it word for word — the
 * field does not repeat the range check, so the two cannot disagree.
 */
export default function IdleThresholdForm() {
    const queryClient = useQueryClient();
    const toast = useToast();

    const settings = useQuery({
        queryKey: productionKeys.settings(),
        queryFn: () => productionApi.getSettings(),
    });
    const stored = settings.data?.idle_after_minutes;

    // What was typed, or null while the field still shows the stored value.
    const [typed, setTyped] = useState<string | null>(null);
    const [failure, setFailure] = useState<string | null>(null);
    const value = typed ?? (stored === undefined ? '' : String(stored));

    const save = useMutation({
        mutationFn: (minutes: number) => productionApi.setIdleThreshold(minutes),
        onMutate: () => setFailure(null),
        onSuccess: (answer) => {
            queryClient.setQueryData(productionKeys.settings(), answer);
            setTyped(null);
            if (answer.idle_after_minutes !== undefined) {
                toast.success(`Поріг простою: ${idleText(answer.idle_after_minutes)}.`);
            }
        },
        onError: (err) => setFailure(stationErrorText(err)),
    });

    const minutes = Number(value);
    const unchanged = stored !== undefined && minutes === stored;
    const unreadable = value.trim() === '' || !Number.isInteger(minutes);

    const submit = (event: SyntheticEvent) => {
        event.preventDefault();
        if (unreadable) {
            setFailure('Введіть ціле число хвилин від 15 до 480.');
            return;
        }
        save.mutate(minutes);
    };

    return (
        <div className="mt-6 border-t border-line pt-4">
            <form onSubmit={submit} className="flex flex-col gap-3 sm:flex-row sm:items-end">
                <div className="sm:w-56">
                    <Input
                        inputSize="sm"
                        type="number"
                        inputMode="numeric"
                        step={1}
                        label="Поріг простою, хв"
                        value={value}
                        disabled={settings.isPending}
                        onChange={(e) => setTyped(e.target.value)}
                    />
                </div>
                <p className="min-w-0 flex-1 text-sm text-ink-muted">
                    {stored === undefined
                        ? 'Якщо людина за столом довго нічого не сканує, бригадири й старші її ділянки отримують повідомлення.'
                        : `Зараз: ${idleText(stored)}. Якщо людина за столом стільки нічого не сканує (перерви й час до початку зміни не рахуються), бригадири й старші її ділянки отримують повідомлення в Telegram.`}
                </p>
                <Button
                    type="submit"
                    size="sm"
                    variant="primary"
                    isLoading={save.isPending}
                    disabled={unchanged || settings.isPending}
                >
                    Зберегти поріг
                </Button>
            </form>
            {failure && (
                <p role="alert" className="mt-2 text-sm font-semibold text-danger">
                    {failure}
                </p>
            )}
        </div>
    );
}
