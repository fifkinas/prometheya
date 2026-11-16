import React, { useEffect, useState } from 'react';
import { ChevronDown } from 'lucide-react';

import { useMotionAllowed } from '@/hooks/useMotionAllowed';
import { usePersistentState } from '@/hooks/usePersistentState';

/** `--dur-2`: how long the body takes to unfold. */
const COLLAPSIBLE_OPEN_MS = 200;

export interface CollapsibleProps {
    /** What the section is, shown on the button that opens it. */
    title: React.ReactNode;
    /**
     * Remembered under this localStorage key, per browser.
     *
     * Required rather than optional: a fold that forgets is worse than no fold
     * at all — the director closes the six panels below the fold, and they are
     * all back the next time the panel is opened.
     */
    storageKey: string;
    /** Open on the very first visit, before anything has been remembered. */
    defaultOpen?: boolean;
    /** A count, a status, anything short that belongs beside the title. */
    badge?: React.ReactNode;
    children: React.ReactNode;
}

/**
 * One foldable section, with its open state kept per browser.
 *
 * «Огляд» was ten panels in a column, and answering «что сейчас на заводе»
 * meant scrolling past the salary rates and the broadcast form to get to the
 * roster. The panels did not stop being useful; they stopped needing to be on
 * screen at once.
 *
 * The body is UNMOUNTED while folded, deliberately. Half of these panels run
 * their own queries, and a director who never opens «Друк по типах» should not
 * be paying for its refetch every two minutes on a shop tablet. The cost is
 * that opening one costs a fetch, which is the right way round.
 *
 * «Р-27i» i-3: opening by the header unfolds the body by `grid-template-rows`
 * in 200 ms (`collapsible-opening`, clipped only while it runs). A section
 * remembered open stands open on the first paint; folding is at once, as the
 * body leaves the tree. Nothing unfolds under reduced motion or on a
 * station's screen (`useMotionAllowed`).
 */
export function Collapsible({
    title,
    storageKey,
    defaultOpen = false,
    badge,
    children,
}: CollapsibleProps) {
    const [isOpen, setIsOpen] = usePersistentState<boolean>(storageKey, defaultOpen);
    const bodyId = `${storageKey}-body`;
    const allowed = useMotionAllowed();
    // Set by the press that opens, cleared when the unfold has run; never on mount.
    const [opening, setOpening] = useState(false);
    const toggle = () => {
        setOpening(!isOpen && allowed);
        setIsOpen((open) => !open);
    };
    useEffect(() => {
        if (!opening) return undefined;
        const timer = window.setTimeout(() => setOpening(false), COLLAPSIBLE_OPEN_MS);
        return () => window.clearTimeout(timer);
    }, [opening]);

    return (
        <div className="rounded-lg border border-line bg-surface">
            <button
                type="button"
                aria-expanded={isOpen}
                aria-controls={bodyId}
                onClick={toggle}
                className="flex w-full cursor-pointer items-center justify-between gap-3 rounded-lg px-5 py-4 text-left transition-colors hover:bg-surface-hover"
            >
                <span className="flex min-w-0 items-center gap-3">
                    <span className="truncate text-base font-semibold tracking-tight text-ink">
                        {title}
                    </span>
                    {badge}
                </span>
                <ChevronDown
                    size={18}
                    aria-hidden="true"
                    className={`shrink-0 text-ink-muted transition-transform duration-200 motion-reduce:transition-none ${
                        isOpen ? 'rotate-180' : ''
                    }`}
                />
            </button>

            {/* `hidden` on the region as well as the conditional render: an
                assistive technology walking the tree by id must not be told
                about a panel that is not there. */}
            <div
                id={bodyId}
                hidden={!isOpen}
                data-opening={opening || undefined}
                className={`collapsible-body ${opening ? 'collapsible-opening' : ''}`}
            >
                {/* The grid's one row; the padding lives inside it, so a
                    folded row is 0 px and not the padding's 20. */}
                <div>
                    <div className="px-5 pb-5">{isOpen && children}</div>
                </div>
            </div>
        </div>
    );
}
