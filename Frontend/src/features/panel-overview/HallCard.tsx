import { Armchair, ArrowRight } from 'lucide-react';

import { count } from './overviewWords';
import type { HallReads } from './useHallLive';

/**
 * «Зал: сидять · вільних · очікуються» under the stages, and the way into
 * «Хто де сидить». The same `HallLive` that tab draws, so the two never
 * disagree. «очікуються» is said only when the day's plan was read (rank 5):
 * without it nobody is known to be expected, which is not the same as nobody.
 */
export default function HallCard({
    hall,
    onOpen,
    when,
}: {
    hall: HallReads;
    onOpen: () => void;
    /** «сьогодні, 06.11 · станом на 12:40»: the day and hour of the whole screen. */
    when?: string | undefined;
}) {
    const { live, tables } = hall;
    const line =
        'col-span-2 flex flex-wrap items-center gap-x-5 gap-y-1 border-t border-line px-[18px] py-2.5 text-[14px] text-ink-muted tabular-nums md:col-span-5 [@media(max-height:820px)]:py-2';
    const link = (
        <button
            type="button"
            onClick={onOpen}
            className={`${when ? 'ml-auto xl:ml-0 ' : 'ml-auto '}inline-flex items-center gap-1 rounded-md px-2 py-1 text-[13.5px] font-semibold text-accent-text hover:bg-surface-hover focus-visible:outline-2 focus-visible:outline-accent`}
        >
            Хто де сидить
            <ArrowRight size={16} aria-hidden="true" />
        </button>
    );

    let body;
    if (tables.isPending) body = <span>Зал: столи ще читаються</span>;
    else if (!live) {
        body = (
            <span role="alert" className="font-semibold text-danger">
                Зал: сервер не відповів, столи не прочитано
            </span>
        );
    } else if (live.seated + live.free === 0 && live.zones.length === 0) {
        body = <span>Зал: столів ще немає - їх додають у конструкторі залу</span>;
    } else {
        // A phone gives the three counts a column each, figure over word, so
        // they never wrap into a ragged second line; from `md:` they run in
        // the line as «Зал: сидять 14 · вільних 5 · очікуються 3».
        const cell = 'flex flex-col items-start md:flex-row md:items-baseline md:gap-1';
        const big = 'order-first text-[20px] font-bold md:order-none md:text-[15px]';
        body = (
            <div className="grid w-full grid-cols-3 gap-2 md:flex md:w-auto md:gap-x-5">
                <span className={cell}>
                    <span>
                        <span className="hidden md:inline">Зал: </span>сидять{' '}
                    </span>
                    <b className={`${big} text-ink`}>{count(live.seated)}</b>
                </span>
                <span className={cell}>
                    вільних <b className={`${big} text-ink`}>{count(live.free)}</b>
                </span>
                {live.expected && (
                    <span className={cell}>
                        очікуються{' '}
                        <b className={`${big} text-warning`}>{count(live.expected.length)}</b>
                    </span>
                )}
            </div>
        );
    }

    return (
        <div className={line} data-testid="hall-line">
            <Armchair size={18} aria-hidden="true" className="hidden shrink-0 md:block" />
            {body}
            {when && (
                <span className="ml-auto hidden text-[12.5px] text-ink-subtle xl:inline">
                    {when}
                </span>
            )}
            {link}
        </div>
    );
}
