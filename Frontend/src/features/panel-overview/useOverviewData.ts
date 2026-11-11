import { useEffect, useMemo, useRef } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';

import { ordersApi } from '@/api/orders.api';
import { overviewApi } from '@/api/overview.api';
import { orderKeys, overviewKeys } from '@/api/queryKeys';
import { useChanges } from '@/features/control-panel/changes/useChanges';
import type { DashboardData } from '@/features/control-panel/sections/useDirectorData';

import { foremanRows, peopleToday } from './overviewMath';
import { useHallLive } from './useHallLive';

export interface OverviewRights {
    canViewProduction: boolean;
    canManageOrders: boolean;
    rank: number;
}

/**
 * Everything «Огляд» draws, from reads that already exist.
 *
 * The four counts of the floor and the day's scrap are `/director/production-today`
 * and `/director/quality-today`, behind `view_all_logs` («M2-31»); the orders are
 * «Замовлення»'s list; «Нововведення» is the panel's one five-minute read; the
 * hall is `useHallLive`. None of them polls here: they ride the dashboard's
 * refresh — its 120 s safety net and every push behind it — by being marked
 * stale whenever the dashboard's answer changes, so the screen has one clock
 * and not five.
 */
export function useOverviewData(
    data: DashboardData,
    day: string,
    viewerCode: string | null,
    rights: OverviewRights,
) {
    const queryClient = useQueryClient();

    const floor = useQuery({
        queryKey: overviewKeys.productionToday(),
        queryFn: () => overviewApi.getProductionToday(),
        retry: false,
    });
    const scrap = useQuery({
        queryKey: overviewKeys.qualityToday(),
        queryFn: () => overviewApi.getQualityToday(),
        retry: false,
    });
    const orders = useQuery({
        queryKey: orderKeys.list('placed'),
        queryFn: () => ordersApi.list('placed'),
        enabled: rights.canManageOrders,
        retry: false,
    });
    const changes = useChanges();
    const hall = useHallLive(data.workers, rights.canViewProduction, rights.rank);

    // The dashboard's answer is a new object only when something in it changed
    // (structural sharing); that is the moment the rest is asked again.
    const first = useRef(true);
    useEffect(() => {
        if (first.current) {
            first.current = false;
            return;
        }
        void queryClient.invalidateQueries({ queryKey: overviewKeys.productionToday() });
        void queryClient.invalidateQueries({ queryKey: overviewKeys.qualityToday() });
        void queryClient.invalidateQueries({ queryKey: orderKeys.list('placed') });
    }, [data, queryClient]);

    const people = useMemo(
        () => peopleToday(data.workers, data.liveAttendance, day, viewerCode),
        [data.workers, data.liveAttendance, day, viewerCode],
    );
    const foremen = useMemo(
        () => foremanRows(data.liveShifts, data.liveAttendance, data.workers),
        [data.liveShifts, data.liveAttendance, data.workers],
    );

    return { floor, scrap, orders, changes, hall, people, foremen };
}

export type OverviewData = ReturnType<typeof useOverviewData>;
