import type { ReactNode } from 'react';

import type { StationView } from '@/api/production.api';

import StationPerson from './StationPerson';
import { STATION_WORK_MAIN } from './stationStyles';

/**
 * The work row of a station screen («Р-27», pass 1): the station's own work
 * on the left and, while somebody holds the table, «Людина за столом» on the
 * right — the same column on every station type. A free table keeps the
 * whole row for its work (its login code), as before.
 *
 * «Р-27r» (P-176 D7): the work sits at the same place in the tree whether the
 * table is free or held — only the person column comes and goes. When the
 * free table wrapped its work one level higher, every change of the occupant
 * moved the work to another parent, React mounted it afresh, and the last
 * scan's card played its sound and its red flash again: on 28.11.2026 the
 * person who sat down was greeted by the previous person's refusal.
 *
 * «Р-27x» (P-212, 14.12.2026): while the confirm card is open on a screen
 * that is short of room (`st-short`), the person column gives up a third of
 * its width. The product's picture is what the card is opened for, and on the
 * 11" tablet it was 20 mm wide.
 */
export default function StationWorkArea({
    view,
    children,
}: {
    view: StationView;
    children: ReactNode;
}) {
    const held = view.binding !== null;
    return (
        <div
            className={`${STATION_WORK_MAIN} grid gap-[2vmin] ${
                held
                    ? 'grid-cols-[minmax(0,1.55fr)_minmax(0,1fr)] min-[1600px]:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)] portrait:grid-cols-1 portrait:grid-rows-[minmax(0,1fr)_auto] landscape:st-short:grid-cols-[minmax(0,2.9fr)_minmax(0,1fr)]'
                    : 'grid-cols-[minmax(0,1fr)] grid-rows-[minmax(0,1fr)]'
            }`}
        >
            <div className="flex min-h-0 min-w-0 flex-col gap-[1.5vmin] st-tight:group-has-data-[run-confirm]/station:gap-[4px]">
                {children}
            </div>
            {held && <StationPerson view={view} />}
        </div>
    );
}
