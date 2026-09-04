import { CheckCircle2, Clock, MinusCircle, Package } from 'lucide-react';

import type { WorkSummary } from '@/api/stats.api';
import { Badge, Card, StatCard } from '@/components/ui';
import { findAbsenceReason } from '@/features/control-panel/sections/director.utils';
import { formatFullDate, todayKyivISO } from '@/lib/date';
import { plural } from '@/lib/plural';

/**
 * «Мені явку поставили?» — answered on the worker's own phone.
 *
 * This screen used to show three counters and all three counted printed
 * labels. That is a real number, and it is not the question anybody at a
 * machine has: whether the shift was credited, and how much of it, lived
 * entirely inside a foreman's tablet. The argument that follows a missed mark
 * is then conducted by voice, from memory, days later.
 *
 * Hours and pieces only — and that is now a division of labour, not a ban on
 * money in the cabinet. The owner reversed the 25.08.2026 decision on
 * 03.09.2026: what a person is owed is one tab away, on «Оплата», priced by
 * `services/payments.py` — the same module the office reads, so the phone and
 * the cash drawer cannot disagree about a day. This card deliberately stays
 * hours and pieces, because it answers «мені явку поставили?» and a sum
 * underneath it would answer a different question badly.
 *
 * `date` is the cabinet's «Дані за день». The card's own wording follows it:
 * every «сьогодні» becomes the date when the day on screen is not today, so
 * nobody reads Tuesday's hours as this morning's.
 *
 * The reason dictionary is imported rather than copied. It is the same four
 * facts the roster and the HR calendar render, and its own file says what
 * happens to a dictionary that exists twice.
 */

// «8 год 30 хв», and «9 год» when the minutes are zero — nobody writes «0 хв».
// Not exported: a second export from a component file costs fast refresh, and
// what it produces is asserted through what the card renders.
const formatDuration = (hours: number, minutes: number): string =>
    minutes > 0 ? `${hours} год ${minutes} хв` : `${hours} год`;

/**
 * What the card calls the day it is drawing.
 *
 * Undefined `date` — and today's date — keep the wording the shop floor has
 * been reading since August; anything else is named outright. The alternative,
 * leaving «Сьогоднішня зміна» over Tuesday's hours, is a screen that lies at a
 * glance to somebody who is about to repeat it to a foreman.
 *
 * «Today» is Kyiv's, because this card lives on a phone and the day above it
 * is picked in Kyiv too — comparing against the handset's clock would print a
 * date over the current shift for anybody whose phone roamed east.
 */
interface DayNaming {
    /** «Сьогоднішня зміна» / «Зміна 12.08.2026» */
    shift: string;
    /** «Зроблено сьогодні» / «Зроблено 12.08.2026» */
    made: string;
    /** «Годин за сьогодні не зараховано» / «Годин за цей день не зараховано» */
    noHours: string;
    /** Who is still expected to act — nobody, once the day is past. */
    waiting: string;
}

function nameTheDay(date: string | undefined): DayNaming {
    if (!date || date === todayKyivISO()) {
        return {
            shift: 'Сьогоднішня зміна',
            made: 'Зроблено сьогодні',
            noHours: 'Годин за сьогодні не зараховано',
            waiting:
                'Бригадир заповнює зміну протягом дня. Якщо ввечері порожньо — підійдіть до нього.',
        };
    }
    const shown = formatFullDate(date);
    return {
        shift: `Зміна ${shown}`,
        made: `Зроблено ${shown}`,
        noHours: 'Годин за цей день не зараховано',
        waiting: 'Цього дня вас ніхто не відмітив. Покажіть цей екран бригадиру.',
    };
}

function TodayCard({ today, naming }: { today: WorkSummary['today']; naming: DayNaming }) {
    if (today.state === 'present') {
        return (
            <Card padding="md" className="flex flex-col gap-2">
                <div className="flex items-center justify-between gap-2">
                    <span className="overline">{naming.shift}</span>
                    <Badge tone="success" size="sm">
                        <CheckCircle2 size={12} aria-hidden="true" />
                        Відмічено
                    </Badge>
                </div>
                <span className="text-4xl font-semibold tracking-tight tnum text-ink">
                    {formatDuration(today.hours, today.minutes)}
                </span>
                <span className="text-sm text-ink-muted">Зараховано бригадиром</span>
            </Card>
        );
    }

    if (today.state === 'absent') {
        const reason = findAbsenceReason(today.absence_reason);
        return (
            <Card padding="md" className="flex flex-col gap-2">
                <div className="flex items-center justify-between gap-2">
                    <span className="overline">{naming.shift}</span>
                    <Badge tone={reason?.tone ?? 'danger'} size="sm">
                        <MinusCircle size={12} aria-hidden="true" />
                        Відсутність
                    </Badge>
                </div>
                <span className="text-4xl font-semibold tracking-tight text-ink">
                    {reason?.label ?? 'Прогул'}
                </span>
                <span className="text-sm text-ink-muted">{naming.noHours}</span>
            </Card>
        );
    }

    // Not an alarm, and it must not read like one: until the foreman fills the
    // shift in, this is what every morning looks like. The card says who is
    // expected to act rather than leaving a blank the worker has to interpret —
    // and on a day already past, that nobody is going to fill it in on its own.
    return (
        <Card padding="md" className="flex flex-col gap-2">
            <div className="flex items-center justify-between gap-2">
                <span className="overline">{naming.shift}</span>
                <Badge tone="neutral" size="sm">
                    <Clock size={12} aria-hidden="true" />
                    Очікує
                </Badge>
            </div>
            <span className="text-4xl font-semibold tracking-tight text-ink">Ще не відмічено</span>
            <span className="text-sm text-ink-muted">{naming.waiting}</span>
        </Card>
    );
}

export function ShiftToday({ work, date }: { work: WorkSummary; date?: string }) {
    const naming = nameTheDay(date);
    return (
        <section className="flex flex-col gap-4" aria-label="Зміна і виробіток">
            <TodayCard today={work.today} naming={naming} />

            <StatCard
                label={naming.made}
                value={work.today.pieces}
                hint={`${plural(work.today.pieces, 'штука', 'штуки', 'штук')} придатних`}
                icon={<Package size={16} aria-hidden="true" />}
            />

            <div className="grid grid-cols-2 gap-4">
                <StatCard
                    label="Годин за місяць"
                    value={formatDuration(work.month.hours, work.month.minutes)}
                    hint={`за ${work.month.days} ${plural(work.month.days, 'день', 'дні', 'днів')}`}
                />
                <StatCard label="Штук за місяць" value={work.month.pieces} hint="придатних" />
            </div>
        </section>
    );
}
