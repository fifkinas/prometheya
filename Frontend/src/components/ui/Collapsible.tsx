import React from 'react';
import { ChevronDown } from 'lucide-react';

import { usePersistentState } from '@/hooks/usePersistentState';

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

    return (
        <div className="rounded-lg border border-line bg-surface">
            <button
                type="button"
                aria-expanded={isOpen}
                aria-controls={bodyId}
                onClick={() => setIsOpen((open) => !open)}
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
                    className={`shrink-0 text-ink-muted transition-transform duration-200 ${
                        isOpen ? 'rotate-180' : ''
                    }`}
                />
            </button>

            {/* `hidden` on the region as well as the conditional render: an
                assistive technology walking the tree by id must not be told
                about a panel that is not there. */}
            <div id={bodyId} hidden={!isOpen} className="px-5 pb-5">
                {isOpen && children}
            </div>
        </div>
    );
}
