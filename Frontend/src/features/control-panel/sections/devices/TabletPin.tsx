import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { devicesApi } from '@/api/devices.api';
import { staffKeys } from '@/api/queryKeys';
import { Button, Input, LoadFailed } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';

import { pinStateLine } from './words';

/**
 * «Сервісний PIN планшетів» (P-154 D5): the PIN that opens a tablet's offline
 * door (seven taps in the screen's top left corner, over any page, or on the
 * «Немає зв'язку» card's version line) to the shell's own Wi-Fi card.
 *
 * In the page, never in a modal, and MANAGE_SYSTEM only, as the server's route
 * is. The page never sees the record: the state line says when and by whom.
 * The rules (12–32 digits, not one digit, not a run) are the server's; its
 * refusal is shown under the fields as it came, and the fields keep what was
 * typed so one digit can be fixed. A saved PIN clears both fields.
 */
export default function TabletPinBlock() {
    const queryClient = useQueryClient();
    const [pin, setPin] = useState('');
    const [again, setAgain] = useState('');
    const [refusal, setRefusal] = useState<string | null>(null);
    const state = useQuery({ queryKey: staffKeys.tabletPin(), queryFn: devicesApi.getTabletPin });
    const save = useMutation({
        mutationFn: () => devicesApi.saveTabletPin(pin, again),
        onSuccess: (next) => {
            setPin('');
            setAgain('');
            setRefusal(null);
            queryClient.setQueryData(staffKeys.tabletPin(), next);
        },
        onError: (error) => setRefusal(stationErrorText(error)),
    });

    return (
        <section
            aria-label="Сервісний PIN планшетів"
            className="mt-3 flex flex-col gap-3 border-t border-line pt-4"
        >
            <h3 className="m-0 text-base font-semibold text-ink">Сервісний PIN планшетів</h3>
            {state.isError && (
                <LoadFailed
                    text={`Стан PIN не завантажився: ${stationErrorText(state.error)}`}
                    onRetry={() => void state.refetch()}
                    busy={state.isFetching}
                />
            )}
            {state.data && (
                <p
                    className={
                        state.data.set ? 'm-0 text-sm text-ink' : 'm-0 text-sm text-ink-muted'
                    }
                >
                    {pinStateLine(state.data)}
                </p>
            )}
            <form
                className="flex flex-col gap-3"
                onSubmit={(event) => {
                    event.preventDefault();
                    save.mutate();
                }}
            >
                <div className="flex flex-wrap items-end gap-3">
                    <div className="min-w-0 basis-64">
                        <Input
                            label="Новий PIN (щонайменше 12 цифр)"
                            type="password"
                            inputMode="numeric"
                            autoComplete="new-password"
                            inputSize="sm"
                            maxLength={64}
                            value={pin}
                            onChange={(e) => setPin(e.target.value)}
                        />
                    </div>
                    <div className="min-w-0 basis-64">
                        <Input
                            label="Ще раз"
                            type="password"
                            inputMode="numeric"
                            autoComplete="new-password"
                            inputSize="sm"
                            maxLength={64}
                            value={again}
                            onChange={(e) => setAgain(e.target.value)}
                        />
                    </div>
                    <Button
                        type="submit"
                        variant="outline"
                        size="sm"
                        disabled={pin === '' || again === ''}
                        isLoading={save.isPending}
                    >
                        Зберегти PIN
                    </Button>
                </div>
                {refusal && (
                    <p role="alert" className="m-0 text-sm font-semibold text-danger">
                        {refusal}
                    </p>
                )}
            </form>
            <p className="m-0 text-sm text-ink-muted">
                Цей PIN вводять на самому планшеті, у віконці «Службовий PIN»: його відкривають сім
                швидких дотиків у лівому верхньому куті екрана (оболонка від версії 1.1.0).
            </p>
            <p className="m-0 text-sm text-ink-muted">
                Планшет, який у цей час не на зв'язку, відкриватиметься попереднім PIN, доки не
                вийде на зв'язок - запам'ятайте обидва.
            </p>
        </section>
    );
}
