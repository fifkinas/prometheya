import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';

import { productionApi } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Skeleton } from '@/components/ui';
import PersonScans from '@/features/control-panel/sections/people/PersonScans';
import DayPicker from '@/features/production/DayPicker';
import { daysWindow } from '@/features/production/dayStrip';
import DayTimeline from '@/features/production/DayTimeline';
import { stationErrorText } from '@/features/stations/stationErrors';

interface PersonDayTimelineProps {
    workerId: number;
    /** The panel's day; the strip opens on it and then follows its own picker. */
    attDate: string;
    /** correct_production — the list's rows open «Змінити виріб» («КЯ-14»). */
    canCorrect?: boolean;
    /**
     * «Р-27m»: the picker moves the panel's day instead of its own, so the
     * card has one date. Without it the strip follows its own picker.
     */
    onDayChange?: ((day: string) => void) | undefined;
}

/**
 * «День» on a person's «Сканування» tab («КЯ-15»): the day drawn as a strip
 * above the list of its scans, on «Люди» and in the dossier alike.
 *
 * The picker drives both the strip and the list under it, so one tab never
 * shows two days. It reads the same `GET /production/worker/{id}` the list
 * reads (one cache entry), and the days with scans for its arrows — both
 * behind the route's VIEW_ALL_LOGS and the stealth mask, so a hidden person
 * below the gate is the same «картку не знайдено» the board gives.
 */
export default function PersonDayTimeline({
    workerId,
    attDate,
    canCorrect = false,
    onDayChange,
}: PersonDayTimelineProps) {
    const [picked, setPicked] = useState<{ base: string; day: string } | null>(null);
    // A new panel day starts the strip on it again.
    const day = !onDayChange && picked?.base === attDate ? picked.day : attDate;
    const range = daysWindow(day);

    const scans = useQuery({
        queryKey: productionKeys.workerScans(workerId, day),
        queryFn: () => productionApi.getWorkerScans(workerId, day),
    });
    const days = useQuery({
        queryKey: productionKeys.workerScanDays(workerId, range.from, range.to),
        queryFn: () => productionApi.getWorkerScanDays(workerId, range.from, range.to),
    });

    return (
        <div className="flex flex-col gap-4">
            <section className="flex flex-col gap-3" aria-label="День">
                <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="overline text-ink-muted">День</h3>
                    <DayPicker
                        day={day}
                        onChange={(next) =>
                            onDayChange
                                ? onDayChange(next)
                                : setPicked({ base: attDate, day: next })
                        }
                        days={days.data}
                    />
                </div>
                {days.isError && (
                    <p className="text-xs text-ink-muted">
                        {`Дні зі скануваннями не завантажилися (${stationErrorText(days.error)}) — стрілки вимкнено, день можна вибрати в полі дати.`}
                    </p>
                )}
                {scans.isPending ? (
                    <Skeleton lines={3} />
                ) : scans.isError ? (
                    <p role="alert" className="text-sm text-danger">
                        {stationErrorText(scans.error)}
                    </p>
                ) : (
                    <DayTimeline data={scans.data} day={day} />
                )}
            </section>
            <PersonScans workerId={workerId} attDate={day} canCorrect={canCorrect} />
        </div>
    );
}
