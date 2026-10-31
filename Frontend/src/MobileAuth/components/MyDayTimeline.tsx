import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';

import { authApi } from '@/api/authService';
import { authKeys } from '@/api/queryKeys';
import DayPicker from '@/features/production/DayPicker';
import { daysWindow } from '@/features/production/dayStrip';
import DayTimeline from '@/features/production/DayTimeline';
import { stationErrorText } from '@/features/stations/stationErrors';

interface MyDayTimelineProps {
    /** The day «Дані за день» is showing; the strip opens on it. */
    day: string;
}

/**
 * «Мій день» on the phone's «Огляд» («КЯ-15»): the person's own day as the
 * strip management reads, from their own `/profile/production` — the same
 * cache entry the block above reads, so opening it costs no second request
 * for the day already on screen. Self-scoped: no worker id anywhere, no new
 * right; the arrows read `/profile/production/days`.
 */
export function MyDayTimeline({ day: base }: MyDayTimelineProps) {
    const [picked, setPicked] = useState<{ base: string; day: string } | null>(null);
    const day = picked?.base === base ? picked.day : base;
    const range = daysWindow(day);

    const production = useQuery({
        queryKey: authKeys.myProduction(day),
        queryFn: () => authApi.getMyProduction(day),
        staleTime: 30_000,
    });
    const days = useQuery({
        queryKey: authKeys.myScanDays(range.from, range.to),
        queryFn: () => authApi.getMyScanDays(range.from, range.to),
        staleTime: 60_000,
    });

    return (
        <div className="flex flex-col gap-3">
            <DayPicker
                day={day}
                onChange={(next) => setPicked({ base, day: next })}
                days={days.data}
            />
            {production.isPending ? (
                <p className="text-sm text-ink-muted">Завантажуємо день…</p>
            ) : production.isError ? (
                <p role="alert" className="text-sm font-semibold text-danger">
                    {stationErrorText(production.error)}
                </p>
            ) : (
                <DayTimeline data={production.data} day={day} />
            )}
        </div>
    );
}
