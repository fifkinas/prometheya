import type { ReactNode } from 'react';

import type { StationView } from '@/api/production.api';

import StationPerson from './StationPerson';
import { STATION_WORK_MAIN } from './stationStyles';

/**
 * The work row of a station screen («Р-27», pass 1): the station's own work
 * on the left and, while somebody holds the table, «Людина за столом» on the
 * right — the same column on every station type. A free table keeps the
 * whole row for its work (its login code), as before.
 */
export default function StationWorkArea({
    view,
    children,
}: {
    view: StationView;
    children: ReactNode;
}) {
    if (!view.binding) return <div className={STATION_WORK_MAIN}>{children}</div>;
    return (
        <div
            className={`${STATION_WORK_MAIN} grid grid-cols-[minmax(0,1.55fr)_minmax(0,1fr)] gap-[2vmin] min-[1600px]:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)] portrait:grid-cols-1 portrait:grid-rows-[minmax(0,1fr)_auto]`}
        >
            <div className="flex min-h-0 min-w-0 flex-col gap-[1.5vmin]">{children}</div>
            <StationPerson view={view} />
        </div>
    );
}
