import { queryOptions } from '@tanstack/react-query';

import { orderInsightApi, type TrendPeriod } from '@/api/orderInsight.api';
import { orderKeys } from '@/api/queryKeys';

/** «Сьогодні» beside every order, and the plant's line over the table («ЗВ-13»). */
export const trendQuery = (period: TrendPeriod) =>
    queryOptions({
        queryKey: orderKeys.trend(period),
        queryFn: () => orderInsightApi.trend(period),
    });

/** The battery's own page («ЗВ-14»). */
export const batteryInsightQuery = (batteryId: number) =>
    queryOptions({
        queryKey: orderKeys.battery(batteryId),
        queryFn: () => orderInsightApi.battery(batteryId),
    });
