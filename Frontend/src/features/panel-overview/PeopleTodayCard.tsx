import { Badge, RollingFigure } from '@/components/ui';

import { count } from './overviewWords';
import type { PeopleToday } from './overviewMath';
import { CardLink, CardNote, OverviewCard } from './parts';

function Figure({ n, label, warn = false }: { n: number; label: string; warn?: boolean }) {
    return (
        <div className="flex min-w-0 flex-col">
            <span
                className={`text-[28px] font-extrabold leading-none tracking-tight tabular-nums md:text-[32px] [@media(max-height:820px)]:md:text-[28px] ${warn ? 'text-warning' : 'text-ink'}`}
            >
                {/* «Р-27i» i-3: rolls when a mark changes it on screen. */}
                <RollingFigure value={n} format={count} />
            </span>
            <span className="mt-1 text-[13px] text-ink-muted">{label}</span>
        </div>
    );
}

/**
 * «Люди сьогодні»: the day's attendance as four counts and the reasons —
 * no list; the list is «Табель». The roster rule is `RosterPanel`'s, applied
 * in `peopleToday`, so the figures here and the roster there count the same
 * people.
 */
export default function PeopleTodayCard({
    people,
    seated,
    onTimesheet,
}: {
    people: PeopleToday;
    /** People at a table now; null when the hall is not read for this viewer. */
    seated: number | null;
    onTimesheet: () => void;
}) {
    const link = <CardLink label="Табель" onClick={onTimesheet} />;
    if (people.listed === 0) {
        return (
            <OverviewCard id="people" title="Люди сьогодні" aside={link}>
                <CardNote>У табелі на сьогодні нікого немає.</CardNote>
            </OverviewCard>
        );
    }
    if (people.present === 0 && people.absent === 0) {
        return (
            <OverviewCard id="people" title="Люди сьогодні" aside={link}>
                <CardNote>
                    Ще нікого не відмічено: {count(people.unmarked)} з {count(people.listed)} без
                    відмітки.
                </CardNote>
            </OverviewCard>
        );
    }
    return (
        <OverviewCard id="people" title="Люди сьогодні" aside={link}>
            <div className="grid grid-cols-3 gap-3 px-4 pb-2 pt-1">
                <Figure n={people.present} label={`на зміні з ${count(people.listed)}`} />
                {seated !== null && <Figure n={seated} label="за столами" />}
                <Figure n={people.unmarked} label="без відмітки" warn={people.unmarked > 0} />
            </div>
            <div className="flex flex-wrap gap-1.5 px-4 pb-3 tabular-nums">
                {people.reasons.map((reason) => (
                    <Badge
                        key={reason.id}
                        tone={reason.id === 'truancy' && reason.count > 0 ? 'danger' : 'neutral'}
                    >
                        {reason.label} {count(reason.count)}
                    </Badge>
                ))}
            </div>
        </OverviewCard>
    );
}
