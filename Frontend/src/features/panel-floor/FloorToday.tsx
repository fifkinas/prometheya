import type { ForemanState } from '@/api/floor.api';
import { Badge, type BadgeTone } from '@/components/ui';
import { CardNote, OverviewCard } from '@/features/panel-overview/parts';
import { count } from '@/features/panel-overview/overviewWords';

import FloorFrame from './FloorFrame';

const TONE: Record<ForemanState['state'], BadgeTone> = {
    submitted: 'success',
    open: 'warning',
    none: 'neutral',
};

/**
 * «Огляд › Сьогодні» for the order partner («ЗВ-4»): the foremen's states in
 * three words and who is on shift by the statements handed in. Read-only; the
 * names come in the house order «посада → прізвище» from the server, and a
 * hidden or archived person reads «приховано».
 *
 * «На зміні» names its source (S2, 10.12.2026): the count stands beside the
 * words «за поданими відомостями», because a foreman's draft is not counted
 * and a bare «На зміні 0» at nine in the morning read as an empty floor.
 * Before any statement is handed in the card says so in a sentence and shows
 * no number at all.
 */
export default function FloorToday() {
    return (
        <FloorFrame testId="floor-today">
            {({ today }) => (
                <div className="grid gap-3.5 lg:grid-cols-2">
                    <OverviewCard
                        id="floor-foremen"
                        title="Бригадири"
                        aside={
                            today.foremen.length > 0 ? (
                                <span className="text-[13px] font-semibold text-ink-muted tabular-nums">
                                    здали {count(today.submitted)} з {count(today.foremen.length)}
                                </span>
                            ) : null
                        }
                    >
                        {today.foremen.length === 0 ? (
                            <CardNote>Сьогодні бригадирів у списку немає.</CardNote>
                        ) : (
                            <ul className="m-0 list-none p-0">
                                {today.foremen.map((foreman, index) => (
                                    <li
                                        key={`${foreman.name}-${String(index)}`}
                                        className="flex items-center gap-3 border-t border-line px-4 py-2 text-[14px] first:border-t-0"
                                    >
                                        <span className="min-w-0 truncate text-ink">
                                            {foreman.name}
                                        </span>
                                        <span className="ml-auto shrink-0">
                                            <Badge tone={TONE[foreman.state]}>{foreman.word}</Badge>
                                        </span>
                                    </li>
                                ))}
                            </ul>
                        )}
                    </OverviewCard>
                    <OverviewCard
                        id="floor-people"
                        title="На зміні"
                        aside={
                            today.submitted > 0 ? (
                                <span className="text-[13px] font-semibold text-ink-muted tabular-nums">
                                    {count(today.on_shift)} за поданими відомостями
                                </span>
                            ) : null
                        }
                    >
                        {today.submitted === 0 ? (
                            <CardNote>
                                Поки жоден бригадир не здав зміну — тут з’являться люди з поданих
                                відомостей.
                            </CardNote>
                        ) : today.people.length === 0 ? (
                            <CardNote>У поданих відомостях сьогодні немає присутніх.</CardNote>
                        ) : (
                            <ul className="m-0 grid list-none grid-cols-[repeat(auto-fill,minmax(180px,1fr))] gap-x-4 px-4 pb-3 pt-0">
                                {today.people.map((name, index) => (
                                    <li
                                        key={`${name}-${String(index)}`}
                                        className="truncate py-1 text-[14px] text-ink"
                                    >
                                        {name}
                                    </li>
                                ))}
                            </ul>
                        )}
                    </OverviewCard>
                </div>
            )}
        </FloorFrame>
    );
}
