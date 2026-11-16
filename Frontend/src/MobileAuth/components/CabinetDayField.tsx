import { CalendarDays } from 'lucide-react';

import { Card } from '@/components/ui';
import { todayKyivISO } from '@/lib/date';

interface CabinetDayFieldProps {
    /** The day on screen, as an ISO date. */
    day: string;
    onChange: (day: string) => void;
}

/**
 * «Дані за день»: the floor cabinet's «Табель» and the home cabinet's
 * «Виробіток і норма» («СК-45») pick their day with this one field.
 *
 * `max` is today IN KYIV — a day that has not happened is refused by the
 * server anyway, and a picker that offers one invites the refusal.
 */
export function CabinetDayField({ day, onChange }: CabinetDayFieldProps) {
    return (
        <Card padding="md">
            <label className="flex max-w-full min-w-0 flex-col gap-2 sm:max-w-[280px]">
                <span className="flex items-center gap-2 text-sm font-semibold text-ink">
                    <CalendarDays size={16} aria-hidden="true" />
                    Дані за день
                </span>
                <input
                    type="date"
                    value={day}
                    max={todayKyivISO()}
                    onChange={(e) => {
                        if (e.target.value) onChange(e.target.value);
                    }}
                    className="max-w-full min-w-0 rounded-lg border border-line-strong bg-surface-raised/50 px-4 py-3 text-sm font-semibold text-ink shadow-sm outline-none transition-colors focus:border-accent"
                />
            </label>
        </Card>
    );
}
