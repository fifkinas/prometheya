import { CheckCircle2, Clock, MinusCircle, Package } from 'lucide-react';

import type { WorkSummary } from '@/api/stats.api';
import { Badge, Card, StatCard } from '@/components/ui';
import { findAbsenceReason } from '@/features/control-panel/sections/director.utils';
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
 * Hours and pieces only. Money stays with the accounting office (owner
 * decision, 25.08.2026): a sum on a phone is an argument about a calculation
 * nobody in this system is running, while hours and pieces are facts that can
 * be checked against the foreman the same afternoon.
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

function TodayCard({ today }: { today: WorkSummary['today'] }) {
    if (today.state === 'present') {
        return (
            <Card padding="md" className="flex flex-col gap-2">
                <div className="flex items-center justify-between gap-2">
                    <span className="overline">Сьогоднішня зміна</span>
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
                    <span className="overline">Сьогоднішня зміна</span>
                    <Badge tone={reason?.tone ?? 'danger'} size="sm">
                        <MinusCircle size={12} aria-hidden="true" />
                        Відсутність
                    </Badge>
                </div>
                <span className="text-4xl font-semibold tracking-tight text-ink">
                    {reason?.label ?? 'Прогул'}
                </span>
                <span className="text-sm text-ink-muted">Годин за сьогодні не зараховано</span>
            </Card>
        );
    }

    // Not an alarm, and it must not read like one: until the foreman fills the
    // shift in, this is what every morning looks like. The card says who is
    // expected to act rather than leaving a blank the worker has to interpret.
    return (
        <Card padding="md" className="flex flex-col gap-2">
            <div className="flex items-center justify-between gap-2">
                <span className="overline">Сьогоднішня зміна</span>
                <Badge tone="neutral" size="sm">
                    <Clock size={12} aria-hidden="true" />
                    Очікує
                </Badge>
            </div>
            <span className="text-4xl font-semibold tracking-tight text-ink">Ще не відмічено</span>
            <span className="text-sm text-ink-muted">
                Бригадир заповнює зміну протягом дня. Якщо ввечері порожньо — підійдіть до нього.
            </span>
        </Card>
    );
}

export function ShiftToday({ work }: { work: WorkSummary }) {
    return (
        <section className="flex flex-col gap-4" aria-label="Зміна і виробіток">
            <TodayCard today={work.today} />

            <StatCard
                label="Зроблено сьогодні"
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
