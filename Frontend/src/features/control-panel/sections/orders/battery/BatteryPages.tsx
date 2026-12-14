import { useCallback, useLayoutEffect, type ReactNode } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';

import { OpenBatteryContext } from '../openBattery';
import { BatteryPage } from './BatteryPage';

const idIn = (params: URLSearchParams, name: string): number | null => {
    const id = Number(params.get(name));
    return Number.isInteger(id) && id > 0 ? id : null;
};

/** Marks an address this page put there itself: «Назад» may step back over it. */
const INSIDE = { state: { inside: true } };

/**
 * The battery's page over a tab of «Виробництво» («ЗВ-14»), at an address of
 * its own: `?battery=7`, and `&order=4` for an order opened from it. The
 * browser's «Назад», a reload and a link sent to a colleague all work, and the
 * tab under it stays mounted, so the list is as it was left: its search, its
 * opened rows, its place on the screen.
 */
export function BatteryPages({
    backLabel,
    order,
    onCatalog,
    children,
}: {
    backLabel: string;
    /** An order opened from the battery's page; its own way back calls `leave`. */
    order: (id: number, leave: () => void) => ReactNode;
    onCatalog?: (() => void) | undefined;
    children: ReactNode;
}) {
    const navigate = useNavigate();
    const location = useLocation();
    const params = new URLSearchParams(location.search);
    const battery = idIn(params, 'battery');
    const opened = battery === null ? null : idIn(params, 'order');

    const open = useCallback(
        (id: number) => void navigate({ search: `?battery=${id}` }, INSIDE),
        [navigate],
    );
    // Arrived by a link there is nothing of ours behind: the address one step
    // up takes the place of this one.
    const back = (search: string) => {
        const inside = (location.state as { inside?: boolean } | null)?.inside === true;
        if (inside) void navigate(-1);
        else void navigate({ search }, { replace: true });
    };

    const under = battery === null;
    useLayoutEffect(() => {
        if (under) return;
        const left = window.scrollY;
        window.scrollTo(0, 0);
        return () => window.scrollTo(0, left);
    }, [under]);

    return (
        <OpenBatteryContext value={open}>
            <div hidden={!under}>{children}</div>
            {battery !== null &&
                (opened !== null ? (
                    <div key={`order-${opened}`}>
                        {order(opened, () => back(`?battery=${battery}`))}
                    </div>
                ) : (
                    <BatteryPage
                        key={battery}
                        batteryId={battery}
                        backLabel={backLabel}
                        onBack={() => back('')}
                        onOpenOrder={(id) =>
                            void navigate({ search: `?battery=${battery}&order=${id}` }, INSIDE)
                        }
                        onCatalog={onCatalog}
                    />
                ))}
        </OpenBatteryContext>
    );
}
