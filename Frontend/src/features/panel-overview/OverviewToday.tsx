import { useRef } from 'react';

import type { DashboardData } from '@/features/control-panel/sections/useDirectorData';
import { kyivClock } from '@/features/control-panel/sections/production/kyivClock';
import { todayKyivISO } from '@/lib/date';
import { CardBoundary } from '@/TabletApp/components/CardBoundary';

import ChangesCard from './ChangesCard';
import DefectCard from './DefectCard';
import ForemenCard from './ForemenCard';
import HallCard from './HallCard';
import OrdersCard from './OrdersCard';
import { dayMonth } from './overviewWords';
import OutputCards from './OutputCards';
import PeopleTodayCard from './PeopleTodayCard';
import { useFitHeight } from './useFitHeight';
import { useOverviewData } from './useOverviewData';
import { useViewerRights } from './useViewerRights';

export interface OverviewTodayProps {
    data: DashboardData;
    viewerCode: string | null;
    /** view_production: the hall line, «за столами» and the tables' count. */
    canViewProduction: boolean;
    /** The viewer's rank: the day's plan («очікуються») opens at 5. */
    rank: number;
    /** «Табель» → the inner tab «Вивантаження й табель». */
    onOpenTimesheet: () => void;
    /** «Хто де сидить» → the inner tab beside this one. */
    onOpenHall: () => void;
    /** «Усі» → the «Нововведення» section; absent, the link is not drawn. */
    onOpenChanges?: (() => void) | undefined;
    /** «Усі замовлення» → the «Замовлення» section; absent, the link is not drawn. */
    onOpenOrders?: (() => void) | undefined;
    /** A foreman's row of «Зміни бригадирів» → the one person card (P-222). */
    onOpenPerson?: ((workerId: number) => void) | undefined;
}

/** Below this the rows would be slivers; the screen then scrolls rather than lies. */
const MIN_HEIGHT = 400;

/**
 * «Огляд» on one screen («Р-27», S5): the floor by stage and the day's scrap,
 * the hall, the foremen's statements, the people, the orders and the newest
 * changes — and nothing below the fold at 1024×768 and up. The height is
 * measured, the two lower rows share what is left, and a long list scrolls
 * inside its card rather than pushing the page.
 */
export default function OverviewToday({
    data,
    viewerCode,
    canViewProduction,
    rank,
    onOpenTimesheet,
    onOpenHall,
    onOpenChanges,
    onOpenOrders,
    onOpenPerson,
}: OverviewTodayProps) {
    const today = todayKyivISO();
    const rights = useViewerRights();
    const canManageOrders = rights.has('manage_orders');
    const overview = useOverviewData(data, today, viewerCode, {
        canViewProduction,
        canManageOrders,
        rank,
    });
    const { floor, scrap, orders, changes, hall, people, foremen } = overview;

    const ref = useRef<HTMLDivElement>(null);
    const height = useFitHeight(ref, MIN_HEIGHT);
    const asOf =
        floor.dataUpdatedAt > 0 ? kyivClock(new Date(floor.dataUpdatedAt).toISOString()) : null;
    const when = `сьогодні, ${dayMonth(today)}${asOf ? ` · станом на ${asOf}` : ''}`;
    const seated = canViewProduction && hall.live ? hall.live.seated : null;
    // «Р-27f» correction: the window's height is a floor, not a ceiling.
    // Below 800 px of height a row is never shorter than its cards' content
    // (the foremen's and the changes' lists still give way inside, by their
    // own rules), so the cards grow and the page scrolls instead of slicing a
    // chip, an order or a figure at a card's edge. From 800 px the rows split
    // the window evenly as before: everything fits, and a content floor there
    // only took the foremen's second lines away.
    const row =
        'grid gap-3 lg:flex-1 lg:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)] lg:grid-rows-[minmax(0,1fr)] [@media(max-height:799px)]:lg:grid-rows-[minmax(min-content,1fr)] lg:gap-[14px] [@media(max-height:820px)]:lg:gap-2.5';

    return (
        <div
            ref={ref}
            data-testid="overview-today"
            style={height !== null ? { minHeight: height } : undefined}
            className="flex min-h-0 flex-col gap-3 lg:gap-[14px] [@media(max-height:820px)]:lg:gap-2.5"
        >
            {/* The day and the hour of the figures: on the hall line when there
                is one, so the screen spends no row on it. */}
            {!canViewProduction && (
                <p className="m-0 shrink-0 text-[13px] text-ink-muted tabular-nums">{when}</p>
            )}

            {/* Below 1280 px the five cells are equal and pad 16 px: in Plex
                («Р-27f») the fifth cell's «Брак сьогодні» and «з 281 записаних»
                wrapped at 0.9fr, and the taller strip clipped the foremen's
                rows at 1024×768. */}
            <section
                data-card="stages"
                aria-label="Етапи сьогодні"
                className="grid shrink-0 grid-cols-2 overflow-hidden rounded-lg border border-line bg-surface md:grid-cols-[repeat(5,minmax(0,1fr))] xl:grid-cols-[repeat(4,minmax(0,1fr))_minmax(0,0.9fr)]"
            >
                <CardBoundary name="Етапи сьогодні">
                    <OutputCards
                        floor={floor}
                        seatedByKind={canViewProduction ? (hall.live?.seatedByKind ?? null) : null}
                    />
                </CardBoundary>
                <CardBoundary name="Брак сьогодні">
                    <DefectCard scrap={scrap} />
                </CardBoundary>
                {canViewProduction && (
                    <CardBoundary name="Зал">
                        <HallCard hall={hall} onOpen={onOpenHall} when={when} />
                    </CardBoundary>
                )}
            </section>

            <div className={row}>
                <CardBoundary name="Зміни бригадирів">
                    <ForemenCard rows={foremen} onOpen={onOpenPerson} />
                </CardBoundary>
                <CardBoundary name="Люди сьогодні">
                    <PeopleTodayCard
                        people={people}
                        seated={seated}
                        onTimesheet={onOpenTimesheet}
                    />
                </CardBoundary>
            </div>

            <div className={row}>
                {canManageOrders && (
                    <CardBoundary name="Замовлення в роботі">
                        <OrdersCard orders={orders} today={today} onOpenAll={onOpenOrders} />
                    </CardBoundary>
                )}
                <div
                    className={`flex min-h-0 min-w-0 flex-col lg:[contain:size] ${canManageOrders ? '' : 'lg:col-span-2'}`}
                >
                    <CardBoundary name="Нововведення">
                        <ChangesCard changes={changes} onOpenAll={onOpenChanges} />
                    </CardBoundary>
                </div>
            </div>
        </div>
    );
}
