import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';

import type { StaffMember } from '@/api/admin.api';
import { doorApi } from '@/api/door.api';
import { personnelApi } from '@/api/personnel.api';
import { productionApi } from '@/api/production.api';
import { doorKeys, personnelKeys, productionKeys } from '@/api/queryKeys';
import { todayKyivISO } from '@/lib/date';
import { SUPERVISOR_RANK } from '@/lib/roles';

import { listOf } from './listOf';
import { computeHall, type HallLive } from './overviewMath';

/** The tables and the plan move while people sit down; the board's own cadence. */
export const SEATS_POLL_MS = 30_000;
/** The door's day fills as people walk in; «Прохідна» polls it a minute apart. */
export const DOOR_POLL_MS = 60_000;

export interface HallReads {
    /** The plan of the hall, the tables and who sits at them, and the people. */
    live: HallLive | null;
    /** Each read on its own: a card says which one is missing, not «помилка». */
    hall: ReturnType<typeof useHallQueries>['hall'];
    tables: ReturnType<typeof useHallQueries>['tables'];
    plan: ReturnType<typeof useHallQueries>['plan'];
    door: ReturnType<typeof useHallQueries>['door'];
    /** May read the day's plan and the door at all (rank 5, as «Розподіл»). */
    seesPlan: boolean;
    today: string;
}

function useHallQueries(canViewProduction: boolean, seesPlan: boolean, today: string) {
    // The same keys and reads «Розподіл», «Столи» and «Прохідна» use, so a
    // screen open beside this one shares the answer instead of asking twice.
    const hall = useQuery({
        queryKey: productionKeys.hall(),
        queryFn: () => productionApi.getHall(),
        enabled: canViewProduction,
        retry: false,
    });
    const tables = useQuery({
        queryKey: productionKeys.workplaces(),
        queryFn: () => productionApi.getWorkplaces(),
        enabled: canViewProduction,
        refetchInterval: SEATS_POLL_MS,
        retry: false,
    });
    const plan = useQuery({
        queryKey: personnelKeys.board(today),
        queryFn: () => personnelApi.getBoard(today),
        enabled: seesPlan,
        refetchInterval: SEATS_POLL_MS,
        retry: false,
    });
    const door = useQuery({
        queryKey: doorKeys.day(today),
        queryFn: () => doorApi.getDay(today),
        enabled: seesPlan,
        refetchInterval: DOOR_POLL_MS,
        retry: false,
    });
    return { hall, tables, plan, door };
}

/**
 * «Хто де сидить» and the hall line of «Огляд»: one count from one hook.
 *
 * `view_production` reads the drawing and the tables; the plan and the door
 * open at rank 5, the door of «Розподіл» and «Прохідна». Without them the
 * expected people are not known — `live.expected` is null, never an empty
 * list that would read «nobody is expected».
 */
export function useHallLive(
    workers: readonly StaffMember[],
    canViewProduction: boolean,
    rank: number,
): HallReads {
    const today = todayKyivISO();
    const seesPlan = rank >= SUPERVISOR_RANK;
    const { hall, tables, plan, door } = useHallQueries(canViewProduction, seesPlan, today);
    const live = useMemo(() => {
        if (!tables.data) return null;
        return computeHall(
            listOf(hall.data?.items),
            listOf(tables.data),
            plan.data ?? null,
            door.data ?? null,
            workers,
        );
    }, [hall.data, tables.data, plan.data, door.data, workers]);
    return { live, hall, tables, plan, door, seesPlan, today };
}
