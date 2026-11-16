import { createContext, useContext } from 'react';

import { authApi, type MyPay, type MyProduction } from '@/api/authService';
import { homeApi } from '@/api/home.api';
import type { ScanDays } from '@/api/production.api';
import { authKeys, homeKeys } from '@/api/queryKeys';

/**
 * Which door the cabinet's views read through («СК-45», D7, D9).
 *
 * The home cabinet draws «Виплати» and «Виробіток і норма» with the very
 * components the phone cabinet draws them with — `WorkerPayTab`,
 * `MyProductionBlock`, `MyDayTimeline` — so a home reader and a floor reader
 * can never see two versions of one month. What differs is only where the
 * numbers come from (`/auth/profile/*` with the floor cookie, `/home/*` with
 * the home cookie, each under its own cache key) and that home is read-only:
 * no asks to the office, nothing that names another person.
 *
 * The default is the floor, so every screen that does not wrap itself in a
 * provider keeps reading exactly what it read before.
 */
export interface CabinetReads {
    /** A home session: read-only, and the views drop every control that writes. */
    home: boolean;
    pay: (month: string) => { queryKey: readonly unknown[]; queryFn: () => Promise<MyPay> };
    production: (day: string) => {
        queryKey: readonly unknown[];
        queryFn: () => Promise<MyProduction>;
    };
    scanDays: (
        from: string,
        to: string,
    ) => { queryKey: readonly unknown[]; queryFn: () => Promise<ScanDays> };
}

export const FLOOR_READS: CabinetReads = {
    home: false,
    pay: (month) => ({ queryKey: authKeys.myPay(month), queryFn: () => authApi.getMyPay(month) }),
    production: (day) => ({
        queryKey: authKeys.myProduction(day),
        queryFn: () => authApi.getMyProduction(day),
    }),
    scanDays: (from, to) => ({
        queryKey: authKeys.myScanDays(from, to),
        queryFn: () => authApi.getMyScanDays(from, to),
    }),
};

export const HOME_READS: CabinetReads = {
    home: true,
    pay: (month) => ({ queryKey: homeKeys.pay(month), queryFn: () => homeApi.pay(month) }),
    production: (day) => ({
        queryKey: homeKeys.production(day),
        queryFn: () => homeApi.production(day),
    }),
    scanDays: (from, to) => ({
        queryKey: homeKeys.scanDays(from, to),
        queryFn: () => homeApi.scanDays(from, to),
    }),
};

export const CabinetReadsContext = createContext<CabinetReads>(FLOOR_READS);

export function useCabinetReads(): CabinetReads {
    return useContext(CabinetReadsContext);
}
