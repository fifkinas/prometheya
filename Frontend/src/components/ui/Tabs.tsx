import { useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';

import { Badge } from './Badge';

export interface TabItem {
    id: string;
    label: ReactNode;
    badge?: ReactNode;
}

export interface TabsProps {
    tabs: TabItem[];
    active: string;
    onChange: (id: string) => void;
    className?: string;
    /**
     * `lg` is for the tablet: the default tab is 40px tall, which is fine
     * under a mouse and 4px under the 44px this app promises a gloved hand
     * (live-browser pass, 26.08.2026). Desktop tablists keep the default —
     * density is the point there.
     */
    size?: 'md' | 'lg';
    /**
     * What this row of tabs divides — «Розділи», «Про людину».
     *
     * Needed as soon as a screen carries two tablists: «Люди» has a section
     * strip at the top and the person's own tabs below it, and to a screen
     * reader two unnamed tablists are indistinguishable.
     */
    label?: string;
}

/**
 * One sliding thumb instead of per-tab background swaps: the active pill is a
 * single absolutely positioned element translated to the active tab's box.
 * Width/left are measured, not animated as layout properties — the element
 * moves with transform only, so the animation runs on the compositor.
 */
export function Tabs({ tabs, active, onChange, className = '', label, size = 'md' }: TabsProps) {
    const listRef = useRef<HTMLDivElement>(null);
    const [thumb, setThumb] = useState<{ left: number; width: number } | null>(null);

    useLayoutEffect(() => {
        const list = listRef.current;
        if (!list) return;

        const measure = () => {
            const el = list.querySelector<HTMLButtonElement>(`#tab-${CSS.escape(active)}`);
            if (el) setThumb({ left: el.offsetLeft, width: el.offsetWidth });
        };

        measure();
        const ro = new ResizeObserver(measure);
        ro.observe(list);
        return () => ro.disconnect();
    }, [active, tabs.length]);

    const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
        const idx = tabs.findIndex((t) => t.id === active);
        let next = -1;
        if (e.key === 'ArrowRight') next = (idx + 1) % tabs.length;
        else if (e.key === 'ArrowLeft') next = (idx - 1 + tabs.length) % tabs.length;
        else if (e.key === 'Home') next = 0;
        else if (e.key === 'End') next = tabs.length - 1;
        if (next === -1) return;
        e.preventDefault();
        const tab = tabs[next];
        if (!tab) return;
        onChange(tab.id);
        listRef.current?.querySelector<HTMLButtonElement>(`#tab-${CSS.escape(tab.id)}`)?.focus();
    };

    return (
        // The tablist itself does not take focus -- and must not, under the ARIA APG
        // pattern: focus lives on the active tab (roving tabindex below), and keydown
        // bubbles up here from it. The rule does not know about this case.
        // eslint-disable-next-line jsx-a11y/interactive-supports-focus
        <div
            ref={listRef}
            role="tablist"
            aria-label={label}
            onKeyDown={onKeyDown}
            className={`relative flex gap-1 overflow-x-auto scrollbar-hide rounded-md border border-line bg-surface p-1 ${className}`}
        >
            {thumb && (
                <span
                    aria-hidden="true"
                    className="absolute top-1 bottom-1 left-0 rounded-sm bg-surface-raised shadow-1 transition-transform duration-200 ease-swift"
                    style={{ width: thumb.width, transform: `translateX(${thumb.left}px)` }}
                />
            )}
            {tabs.map((tab) => {
                const selected = tab.id === active;
                return (
                    <button
                        key={tab.id}
                        role="tab"
                        id={`tab-${tab.id}`}
                        aria-selected={selected}
                        aria-controls={`panel-${tab.id}`}
                        tabIndex={selected ? 0 : -1}
                        onClick={() => onChange(tab.id)}
                        className={`relative z-[1] flex shrink-0 items-center gap-2 rounded-sm px-4 text-sm font-semibold whitespace-nowrap transition-colors duration-100 ${
                            size === 'lg' ? 'min-h-11 py-2.5' : 'py-2.5'
                        } ${selected ? 'text-ink' : 'text-ink-muted hover:text-ink'}`}
                    >
                        {tab.label}
                        {/* In its own element, and that is the whole reason it
                            exists here. Two bare children of a flex row are
                            merged into ONE anonymous box, so `gap-2` applied
                            to nothing and the count sat welded to the label:
                            «Усі139» (owner, 21.08.2026). */}
                        {tab.badge !== undefined && tab.badge !== null && (
                            <Badge tone="neutral" size="sm">
                                {tab.badge}
                            </Badge>
                        )}
                    </button>
                );
            })}
        </div>
    );
}

export function TabPanel({
    id,
    active,
    children,
}: {
    id: string;
    active: string;
    children: ReactNode;
}) {
    if (id !== active) return null;
    return (
        <div role="tabpanel" id={`panel-${id}`} aria-labelledby={`tab-${id}`} tabIndex={0}>
            {children}
        </div>
    );
}
