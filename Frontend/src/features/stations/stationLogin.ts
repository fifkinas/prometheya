import { createContext, useContext } from 'react';

import type { TablePlan } from '@/api/production.api';
import type { StationLoginQr } from '@/hooks/useStationLoginQr';

/**
 * The phone-login code as the station page shares it with its work screens
 * («СК-17»).
 *
 * The code lives on the page's one socket (`useStationLoginQr`, «СК-9a») and
 * is drawn in one of two places: as the whole work area of a free table that
 * has done nothing yet (`LoginQrTile`), or behind the header's «QR входу»
 * everywhere else. The tile says when it is on screen, and the header offers
 * the button exactly when it is not — so the code is always one glance or
 * one press away, and never on screen twice.
 */
export interface StationLoginContextValue {
    qr: StationLoginQr;
    tableLabel: string;
    /** «Р-27n»: the table's code, for the planned person's photo route. */
    code?: string;
    /** «Р-27n»: today's plan for the table, drawn large while it is free. */
    plan?: TablePlan | null;
    /** «Р-27n»: who may sit here, in Ukrainian; empty for an open table. */
    posts?: readonly string[];
    /** Called by the tile as it appears and goes. */
    setTileShown: (shown: boolean) => void;
}

export const StationLoginContext = createContext<StationLoginContextValue | null>(null);

export function useStationLogin(): StationLoginContextValue | null {
    return useContext(StationLoginContext);
}

/**
 * Whether a work screen may give its whole area to the login code: the page
 * holds one, the kiosk is not refused, and nobody stands at the table. A
 * screen rendered without the page (a test of the screen alone) has none and
 * keeps its own idle look.
 */
export function useFreeTableTile(bound: boolean): boolean {
    const login = useStationLogin();
    return login !== null && !login.qr.locked && !bound;
}

/** «Вхід виконано — {ім'я} за столом»; a hidden worker arrives without a name. */
export function signedInText(name: string, seated: boolean): string {
    if (!seated) return name ? `Вхід виконано - ${name}` : 'Вхід виконано';
    return name ? `Вхід виконано - ${name} за столом` : 'Вхід виконано - ви за столом';
}
