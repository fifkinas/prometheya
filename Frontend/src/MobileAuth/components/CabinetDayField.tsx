import { CalendarDays } from 'lucide-react';

import { Card, DateField } from '@/components/ui';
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
            <div className="max-w-full min-w-0 sm:max-w-[280px]">
                <DateField
                    label={
                        <>
                            <CalendarDays size={16} aria-hidden="true" />
                            Дані за день
                        </>
                    }
                    labelClassName="flex items-center gap-2 text-sm font-semibold text-ink"
                    inputSize="sm"
                    value={day}
                    max={todayKyivISO()}
                    onChange={(iso) => {
                        // An emptied field keeps the day on screen; the field draws it back.
                        if (iso) onChange(iso);
                    }}
                />
            </div>
        </Card>
    );
}
