import { lazy, Suspense, useCallback, useState, type ReactNode } from 'react';
import { useSearchParams } from 'react-router-dom';

/**
 * The drawer comes with its own chunk: the provider sits at the router's root,
 * and the kiosk and the station load it without ever opening a card.
 */
const PersonProfileDrawer = lazy(() =>
    import('./PersonProfileDrawer').then((m) => ({ default: m.PersonProfileDrawer })),
);

/** The address parameter that holds the open card: `?person=<id>`. */
export const PERSON_PARAM = 'person';

/** The open card's person, or null: digits only, so a mangled link opens nothing. */
function personFrom(params: URLSearchParams): number | null {
    const raw = params.get(PERSON_PARAM);
    return raw && /^\d+$/.test(raw) ? Number(raw) : null;
}

/**
 * One drawer for the whole application («Р-27» pass 3, P-97 §9: the drawer's
 * state is in the address).
 *
 * The address is the only state, so there is no context to share: any screen
 * inside the router opens a card with `useOpenProfile()`, and this component —
 * mounted once in `App.tsx`, beside the other app-wide overlays — draws the
 * drawer for whatever `?person=` says. Opening adds the parameter to the open
 * screen as a new history entry, so the back button closes the card and a
 * reload or a pasted link reopens it. Closing removes it in place — a closed
 * card is not a step anybody walks back into. The screen's own parameters are
 * kept both ways. `children`, when given, are drawn first.
 */
export function ProfileDrawerProvider({ children }: { children?: ReactNode }) {
    const [params] = useSearchParams();
    const workerId = personFrom(params);
    const close = useCloseProfile();

    // «Р-27i» i-2: the drawer leaves by its edge (200 ms) rather than in one
    // frame, so the card that was open stays mounted, closed, until its
    // `Modal` says it has left (`onExited`; at once under reduced motion).
    const [leaving, setLeaving] = useState<number | null>(workerId);
    if (workerId !== null && workerId !== leaving) setLeaving(workerId);
    const drawn = workerId ?? leaving;

    return (
        <>
            {children}
            {drawn !== null && (
                <Suspense fallback={null}>
                    <PersonProfileDrawer
                        key={drawn}
                        workerId={drawn}
                        open={workerId !== null}
                        onClose={close}
                        onExited={() => setLeaving(null)}
                    />
                </Suspense>
            )}
        </>
    );
}

/** Open somebody's card in the drawer, over whatever screen is open. */
// eslint-disable-next-line react-refresh/only-export-components
export function useOpenProfile(): (workerId: number) => void {
    const [, setParams] = useSearchParams();
    return useCallback(
        (workerId: number) =>
            setParams((prev) => {
                const next = new URLSearchParams(prev);
                next.set(PERSON_PARAM, String(workerId));
                return next;
            }),
        [setParams],
    );
}

/** Close the open card, as «Закрити» does — for an act lent to the drawer that ends it. */
// eslint-disable-next-line react-refresh/only-export-components
export function useCloseProfile(): () => void {
    const [, setParams] = useSearchParams();
    return useCallback(
        () =>
            setParams(
                (prev) => {
                    const next = new URLSearchParams(prev);
                    next.delete(PERSON_PARAM);
                    return next;
                },
                { replace: true },
            ),
        [setParams],
    );
}
