import { createContext, useContext, useMemo, useState, type ReactNode } from 'react';

import type { GuideTarget } from './GuideViews';

/**
 * Where the station's «Інструкції» sheet stands («ПГ-5b», P-174 D5): open or
 * not, and the way in — a stack whose top is what the sheet shows, empty for
 * its top. Shared by the sheet and every «Що робити?» on the screen, so a
 * press beside a problem sentence opens the sheet at that problem's card, and
 * «Назад» walks back the way the person came.
 */
export type HelpEntry = GuideTarget | { kind: 'instruction'; id: number };

export interface StationHelp {
    open: boolean;
    stack: HelpEntry[];
    setOpen: (open: boolean) => void;
    push: (entry: HelpEntry) => void;
    back: () => void;
    /** «Що робити?»: the sheet opens on this card alone, «Назад» goes to its top. */
    openCard: (id: string) => void;
}

const StationHelpContext = createContext<StationHelp | null>(null);

function useHelpState(): StationHelp {
    const [open, setOpenState] = useState(false);
    const [stack, setStack] = useState<HelpEntry[]>([]);
    return useMemo(
        () => ({
            open,
            stack,
            // Closed, it forgets the way: the next person opens it at its top.
            setOpen: (next: boolean) => {
                setOpenState(next);
                if (!next) setStack([]);
            },
            push: (entry: HelpEntry) => setStack((now) => [...now, entry]),
            back: () => setStack((now) => now.slice(0, -1)),
            openCard: (id: string) => {
                setStack([{ kind: 'card', id }]);
                setOpenState(true);
            },
        }),
        [open, stack],
    );
}

export function StationHelpProvider({ children }: { children: ReactNode }) {
    const help = useHelpState();
    return <StationHelpContext.Provider value={help}>{children}</StationHelpContext.Provider>;
}

/** The screen's shared sheet state, or null outside a station screen. */
// eslint-disable-next-line react-refresh/only-export-components
export const useStationHelp = (): StationHelp | null => useContext(StationHelpContext);

/** The sheet's own state: the screen's when there is one, its own otherwise. */
// eslint-disable-next-line react-refresh/only-export-components
export function useSheetState(): StationHelp {
    const shared = useContext(StationHelpContext);
    const own = useHelpState();
    return shared ?? own;
}
