import {
    createContext,
    Suspense,
    use,
    useContext,
    useEffect,
    useState,
    type ReactNode,
} from 'react';

import { useDelayedFlag } from '@/hooks/useDelayedFlag';

import type { SkeletonShape } from './sections';

/** How long a wait shows nothing, and how long a shown skeleton stays («Р-27i», m2). */
export const SKELETON_DELAY_MS = 180;
export const SKELETON_MIN_MS = 320;

const BLOCK = 'block rounded-sm bg-surface-hover';

/**
 * The shape of the screen that is coming («Р-27i», m2): a table, cards or a
 * form, named by the tab's registry entry, so the space the screen will take
 * is held and the page does not jump twice — once to eight grey lines, again
 * to the real height. Static: nothing pulses, nothing loops.
 *
 * `visible` false keeps the box and paints nothing: the first 180 ms of a
 * wait hold the height without a grey flash.
 */
export function PanelSkeleton({
    shape,
    visible = true,
}: {
    shape: SkeletonShape;
    visible?: boolean;
}) {
    return (
        <div
            aria-hidden="true"
            data-testid="panel-skeleton"
            data-shape={shape}
            data-visible={visible ? 'true' : 'false'}
            className={`min-w-0 ${visible ? '' : 'invisible'}`}
        >
            {shape === 'table' && (
                <div className="rounded-lg border border-line bg-surface p-4">
                    <div className="mb-4 flex gap-2">
                        <span className={`${BLOCK} h-8 w-28`} />
                        <span className={`${BLOCK} h-8 w-24`} />
                        <span className={`${BLOCK} h-8 w-20`} />
                    </div>
                    <span className={`${BLOCK} mb-3 h-4 w-full opacity-70`} />
                    <div className="flex flex-col divide-y divide-line">
                        {Array.from({ length: 8 }, (_, row) => (
                            <div key={row} className="flex items-center gap-4 py-3">
                                <span className={`${BLOCK} h-4 w-2/5`} />
                                <span className={`${BLOCK} h-4 w-1/5`} />
                                <span className={`${BLOCK} ml-auto h-4 w-16`} />
                            </div>
                        ))}
                    </div>
                </div>
            )}
            {shape === 'cards' && (
                <div className="flex flex-col gap-3.5">
                    <div className="grid grid-cols-2 gap-3.5 lg:grid-cols-4">
                        {Array.from({ length: 4 }, (_, card) => (
                            <div
                                key={card}
                                className="rounded-lg border border-line bg-surface p-4"
                            >
                                <span className={`${BLOCK} mb-3 h-3 w-1/2`} />
                                <span className={`${BLOCK} h-8 w-2/3`} />
                            </div>
                        ))}
                    </div>
                    <div className="h-64 rounded-lg border border-line bg-surface p-4">
                        <span className={`${BLOCK} h-4 w-1/3`} />
                    </div>
                </div>
            )}
            {shape === 'form' && (
                <div className="flex max-w-2xl flex-col gap-5 rounded-lg border border-line bg-surface p-5">
                    {Array.from({ length: 4 }, (_, field) => (
                        <div key={field} className="flex flex-col gap-2">
                            <span className={`${BLOCK} h-3 w-32`} />
                            <span className={`${BLOCK} h-11 w-full`} />
                        </div>
                    ))}
                    <span className={`${BLOCK} h-11 w-40`} />
                </div>
            )}
        </div>
    );
}

/**
 * A data wait inside a tab: the children once `waiting` ends, the shaped
 * skeleton in between — nothing for the first 180 ms (the box is held), and
 * once shown, at least 320 ms, so it never blinks.
 */
export function PanelWait({
    waiting,
    shape,
    children,
}: {
    waiting: boolean;
    shape: SkeletonShape;
    children: () => ReactNode;
}) {
    const shown = useDelayedFlag(waiting, SKELETON_DELAY_MS, SKELETON_MIN_MS);
    if (shown) return <PanelSkeleton shape={shape} />;
    if (waiting) return <PanelSkeleton shape={shape} visible={false} />;
    return <>{children()}</>;
}

/**
 * What a boundary knows about its own fallback: when the skeleton became
 * visible, and the one timer its content waits on to keep it the full 320 ms.
 * One per boundary, for its whole life — the fallback and the gate never
 * render in the same commit, so the time passes through this.
 */
class SkeletonHold {
    private shownAt: number | null = null;
    private wait: Promise<void> | null = null;

    /** The fallback's skeleton became visible now (the first time only). */
    noteShown() {
        this.shownAt ??= Date.now();
    }

    /** The rest of the 320 ms as one shared timer, or null when none is left. */
    remaining(): Promise<void> | null {
        if (this.shownAt === null) return null;
        const left = SKELETON_MIN_MS - (Date.now() - this.shownAt);
        if (left <= 0) return null;
        this.wait ??= new Promise((resolve) => setTimeout(resolve, left));
        return this.wait;
    }

    /** The content is on screen: the next suspension starts afresh. */
    reset() {
        this.shownAt = null;
        this.wait = null;
    }
}

const HoldContext = createContext<SkeletonHold | null>(null);

/** The fallback: held box first, the shape after 180 ms; it notes when it showed. */
function HeldFallback({ shape }: { shape: SkeletonShape }) {
    const hold = useContext(HoldContext);
    const shown = useDelayedFlag(true, SKELETON_DELAY_MS, 0);
    useEffect(() => {
        if (shown) hold?.noteShown();
    }, [shown, hold]);
    return (
        <div data-testid="panel-content-loading">
            <PanelSkeleton shape={shape} visible={shown} />
        </div>
    );
}

/**
 * Inside the boundary, in front of the content: once the skeleton has shown,
 * the content waits out the rest of its 320 ms, suspending on the one timer
 * the boundary keeps. A chunk that lands 40 ms after the skeleton appeared
 * would otherwise replace it at once — the blink m2 forbids.
 */
function HoldGate({ children }: { children: ReactNode }) {
    const hold = useContext(HoldContext);
    const wait = hold?.remaining() ?? null;
    if (wait) use(wait);
    useEffect(() => {
        hold?.reset();
    }, [hold]);
    return <>{children}</>;
}

/**
 * The content area's boundary for a lazy screen («Р-27i», m2): the shaped
 * skeleton of the tab, after 180 ms and for at least 320 ms. The caller keys
 * it by the tab, so each tab gets a fresh boundary (and a fresh hold) — the
 * router's navigations run in a transition, which keeps an already revealed
 * boundary on its old content but shows the fallback of a new one.
 */
export function PanelSuspense({ shape, children }: { shape: SkeletonShape; children: ReactNode }) {
    const [hold] = useState(() => new SkeletonHold());
    return (
        <HoldContext value={hold}>
            <Suspense fallback={<HeldFallback shape={shape} />}>
                <HoldGate>{children}</HoldGate>
            </Suspense>
        </HoldContext>
    );
}
