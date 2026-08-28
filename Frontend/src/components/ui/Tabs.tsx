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
    /**
     * Divide the row's width between the tabs instead of letting each take
     * what it wants.
     *
     * The default is a scroller: ten tabs of a director's panel cannot share
     * 400px and must run off the edge. A two-tab strip in a fixed rail is the
     * opposite problem — «Присутні 59 / Відсутні 5» wants ~260px, the tablet's
     * filter rail is 240px, and `overflow-x-auto scrollbar-hide` answered by
     * severing «Відсутні» with nothing on screen to say it was there (owner,
     * 28.08.2026). Use it where the tab count is small and fixed.
     */
    fill?: boolean;
}

/**
 * One sliding thumb instead of per-tab background swaps: the active pill is a
 * single absolutely positioned element translated to the active tab's box.
 * Width/left are measured, not animated as layout properties — the element
 * moves with transform only, so the animation runs on the compositor.
 */
export function Tabs({
    tabs,
    active,
    onChange,
    className = '',
    label,
    size = 'md',
    fill = false,
}: TabsProps) {
    const listRef = useRef<HTMLDivElement>(null);
    const [thumb, setThumb] = useState<{ left: number; width: number } | null>(null);

    // `badges` and not `tabs`: the array is rebuilt on every render of every
    // caller, so depending on it would re-measure on each keystroke; depending
    // on `tabs.length` alone was the bug below. A string of the counts changes
    // exactly when a tab can have changed width for a reason React knows about.
    //
    // Only the primitive ones. A badge can be any node, and an element has no
    // cheap identity to compare — for those the observer on the button below
    // is what notices, one frame later instead of in the same layout pass.
    const badges = tabs
        .map((t) => `${t.id}:${typeof t.badge === 'object' ? '' : String(t.badge ?? '')}`)
        .join('|');

    useLayoutEffect(() => {
        const list = listRef.current;
        if (!list) return;

        const measure = () => {
            const el = list.querySelector<HTMLButtonElement>(`#tab-${CSS.escape(active)}`);
            if (!el) return;
            setThumb({ left: el.offsetLeft, width: el.offsetWidth });
            // On a phone this row is wider than the screen and scrolls. A tab
            // selected by anything other than a tap — the remembered tab on
            // mount, a «Знайти в ростері» jump, an arrow key — was left
            // wherever the scroll happened to be, so the panel opened on
            // «Журнал» with «Огляд» under the thumb off-screen.
            //
            // `scrollLeft` by hand and not `scrollIntoView`: that one takes no
            // axis, and under a sticky header it decides the row is obscured
            // and scrolls the PAGE to uncover it — the panel opened 360px down
            // its own «Огляд». This moves the strip and nothing else, and only
            // when the tab is actually outside it.
            const pad = 8;
            const behind = el.offsetLeft - pad;
            const ahead = el.offsetLeft + el.offsetWidth + pad - list.clientWidth;
            if (list.scrollLeft > behind) list.scrollLeft = behind;
            else if (list.scrollLeft < ahead) list.scrollLeft = ahead;
        };

        measure();
        // Every button, not only the list. The journal's tabs carry counts —
        // «Усі 139», «Люди 12» — and clearing the search box takes them from
        // two digits to three at once. The row itself does not change size (it
        // is full width), so an observer watching only the container never
        // fired, the thumb kept the width and offset of a narrower row, and
        // the pill sat visibly off the tab it belonged to (owner's screenshot,
        // 27.08.2026). What moves the pill is the button moving, so that is
        // what is watched.
        const ro = new ResizeObserver(measure);
        ro.observe(list);
        for (const el of list.querySelectorAll<HTMLButtonElement>('[role="tab"]')) ro.observe(el);
        return () => ro.disconnect();
    }, [active, tabs.length, badges]);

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
            className={`relative flex gap-1 rounded-md border border-line bg-surface p-1 ${
                fill ? '' : 'overflow-x-auto scrollbar-hide'
            } ${className}`}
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
                        // `min-h-11 md:min-h-0`: 44px wherever a finger is the
                        // pointer, and the desktop's own density above that —
                        // a director's tablist is read at arm's length with a
                        // mouse, and stretching every one of its ten tabs to
                        // thumb size there buys nothing and costs a line.
                        // `px-2` under `fill`: the two tabs are sharing a fixed
                        // rail, and 32px of horizontal padding each is what
                        // tipped «Присутні / Відсутні» over 240px in the first
                        // place. The 44px target is a height, and it is kept.
                        className={`relative z-[1] flex items-center gap-2 rounded-sm text-sm font-semibold whitespace-nowrap transition-colors duration-100 ${
                            fill ? 'min-w-0 flex-1 basis-0 justify-center px-2' : 'shrink-0 px-4'
                        } ${
                            size === 'lg' ? 'min-h-11 py-2.5' : 'min-h-11 py-2.5 md:min-h-0'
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
