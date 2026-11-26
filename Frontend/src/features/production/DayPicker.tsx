import { ChevronLeft, ChevronRight } from 'lucide-react';

import { DateField } from '@/components/ui';
import { neighbourDays } from '@/features/production/dayStrip';
import { formatFullDate, todayKyivISO } from '@/lib/date';

interface DayPickerProps {
    day: string;
    onChange: (day: string) => void;
    /** The days with scans around `day`; undefined while they load. */
    days: readonly { day: string; count: number }[] | undefined;
}

/**
 * ‹ date › for a person's day strip. The arrows skip to the previous or next
 * day that HAS scans, so nobody pages through a week of weekends; the date
 * field reaches any day up to today. An arrow with nowhere to go is disabled
 * and says why in its title.
 */
export default function DayPicker({ day, onChange, days }: DayPickerProps) {
    const { previous, next } = neighbourDays(days ?? [], day);
    const arrow =
        'inline-flex h-9 w-9 items-center justify-center rounded-md border border-line text-ink hover:bg-surface-hover disabled:cursor-not-allowed disabled:opacity-40';
    return (
        <div className="flex flex-wrap items-center gap-2">
            <button
                type="button"
                className={arrow}
                disabled={previous === null}
                onClick={() => previous && onChange(previous)}
                aria-label={
                    previous
                        ? `Попередній день зі скануваннями: ${formatFullDate(previous)}`
                        : 'Раніше днів зі скануваннями немає'
                }
                title={
                    previous
                        ? `Попередній день зі скануваннями: ${formatFullDate(previous)}`
                        : 'Раніше днів зі скануваннями немає'
                }
            >
                <ChevronLeft size={18} aria-hidden="true" />
            </button>
            <div className="w-40">
                <DateField
                    inputSize="sm"
                    value={day}
                    max={todayKyivISO()}
                    onChange={(iso) => {
                        // An emptied field keeps the day on screen; the field draws it back.
                        if (iso) onChange(iso);
                    }}
                    aria-label="День, який показати"
                />
            </div>
            <button
                type="button"
                className={arrow}
                disabled={next === null}
                onClick={() => next && onChange(next)}
                aria-label={
                    next
                        ? `Наступний день зі скануваннями: ${formatFullDate(next)}`
                        : 'Пізніше днів зі скануваннями немає'
                }
                title={
                    next
                        ? `Наступний день зі скануваннями: ${formatFullDate(next)}`
                        : 'Пізніше днів зі скануваннями немає'
                }
            >
                <ChevronRight size={18} aria-hidden="true" />
            </button>
        </div>
    );
}
