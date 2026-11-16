import { useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';
import { ChevronLeft, ChevronRight } from 'lucide-react';

import { usePrefersReducedMotion } from '@/hooks/usePrefersReducedMotion';

import { Badge } from './Badge';

export interface TabItem {
    id: string;
    label: ReactNode;
    badge?: ReactNode;
    /**
     * The one tab the screen is built around, drawn as the big button.
     *
     * The cabinet's «Стіл» while the person holds a table (owner, 02.10.2026,
     * «У-0b»: «стол должен становиться такой большой кнопкой»): filled in the
     * accent, and under `fill` twice the share of the row. At most one per
     * strip — two big buttons are none.
     */
    emphasis?: boolean;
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
    /**
     * Put a chevron at each edge the strip can still be scrolled towards.
     *
     * A scroller on a phone says nothing about what is off the edge, and the
     * control panel's twelve sections are read at 360px by a foreman who has
     * never seen the desktop row: «Оплати» was reachable only by guessing that
     * a swipe would do something. A fade would be decoration — it says
     * «there is more» and cannot be pressed; a wrap would cost three lines of
     * a 640px screen. So it is a control, 44px, opaque, drawn only while there
     * is somewhere to go.
     *
     * Off by default: a strip that fits needs nothing, and `fill` never
     * scrolls at all.
     */
    scrollHint?: boolean;
    /**
     * Under `fill`, let a label take a second line instead of ending in an
     * ellipsis («В-27»).
     *
     * The foreman's six tabs at 360px give each about 51px, and «Виробіток»
     * is wider than that in any font. The label itself says where it may
     * break (a soft hyphen in the word) and that it may wrap; this only
     * drops the one-line clip around it and aligns the tabs to the top, so
     * the icons of a one-line and a two-line tab stay on one row. Labels
     * that do not ask to wrap still render on one line.
     */
    wrap?: boolean;
    /**
     * `line`: the tabs as words on a hairline, the selected one underlined in
     * the accent — a section's own row of sub-sections under its heading
     * («Р-27», pass 3; S8's «Люди і години · Виробіток · Брак»). The pill
     * (`pill`, the default) stays for a strip that switches what one card
     * shows. Under `line` the underline is one bar that travels to the
     * pressed tab («Р-27i»; see the bar below).
     */
    variant?: 'pill' | 'line';
    /**
     * A tab is about to be pressed — the pointer is over it, it has focus, a
     * finger touched it («Р-27i», m2). The caller starts what that tab will
     * need (its chunk, its main read), so the press finds it ready.
     */
    onIntent?: (id: string) => void;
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
    scrollHint = false,
    wrap = false,
    variant = 'pill',
    onIntent,
}: TabsProps) {
    const line = variant === 'line';
    const reduced = usePrefersReducedMotion();
    // The underline travels only once the person has switched: its first
    // placement — the mount, a section switch (the caller keys the row by
    // its section) — stands still, so it never slides in from zero.
    const [mountedActive] = useState(active);
    const [switched, setSwitched] = useState(false);
    if (!switched && active !== mountedActive) setSwitched(true);
    // `wrap` means nothing without `fill`: a scroller gives every tab the
    // width its label asks for, so no label ever needs a second line.
    const wraps = fill && wrap;
    const listRef = useRef<HTMLDivElement>(null);
    const [thumb, setThumb] = useState<{ left: number; width: number } | null>(null);
    // Which edge still has tabs behind it. Both stay false without
    // `scrollHint`, which is what keeps the chevrons out of every other
    // tablist in the app.
    const [hint, setHint] = useState({ start: false, end: false });
    // The tab the strip last scrolled into view; see `measure()`.
    const revealed = useRef<string | null>(null);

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

        // Read before it is stored: this runs on every scroll event, and a
        // fresh object would re-render the whole strip for each frame of a
        // flick that changed neither edge.
        const readEdges = () => {
            if (!scrollHint) return;
            const start = list.scrollLeft > 1;
            const end = list.scrollLeft < list.scrollWidth - list.clientWidth - 1;
            setHint((prev) => (prev.start === start && prev.end === end ? prev : { start, end }));
        };

        const measure = () => {
            const el = list.querySelector<HTMLButtonElement>(`#tab-${CSS.escape(active)}`);
            if (!el) {
                readEdges();
                return;
            }
            const left = el.offsetLeft;
            const width = el.offsetWidth;
            setThumb((prev) =>
                prev?.left === left && prev.width === width ? prev : { left, width },
            );
            // Only a tab that BECAME active moves the strip («Р-28», P-19).
            // This also runs from the observer, and on a phone a swipe is
            // what resizes the row: a chevron appearing or going adds or
            // drops `pl-11` / `pr-11`, the content box changes, the observer
            // fires. Swiped to the far end, the right chevron went, and with
            // «Огляд» active and off-screen the strip was thrown 1 671px back
            // to it under the finger — «Оплати» could never stay in view
            // (390px, CPU ×4, measured on the e2e stack). A resize moves the
            // pill; the scroll position is the person's.
            if (revealed.current === active) {
                readEdges();
                return;
            }
            revealed.current = active;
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
            readEdges();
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
        list.addEventListener('scroll', readEdges, { passive: true });
        return () => {
            ro.disconnect();
            list.removeEventListener('scroll', readEdges);
        };
        // The chevrons are deliberately NOT a dependency here, although a
        // chevron appearing adds `pl-11` and moves every tab 44px. Re-running
        // the effect on them feeds its own output back into its own input —
        // measuring moves `scrollLeft`, `scrollLeft` decides the chevrons, the
        // chevrons re-run the measurement — and React stops a component at
        // fifty of those. The observer above already covers the case: a
        // ResizeObserver watches the CONTENT box, and padding is exactly what
        // shrinks it.
    }, [active, tabs.length, badges, scrollHint]);

    // One screenful per press, and the strip's own width is the screenful.
    // Instant, never `behavior: 'smooth'`: no smooth scrolling anywhere (the
    // owner's rule of 30.10.2026, restated for «Р-27i»).
    const step = (dir: -1 | 1) => {
        const list = listRef.current;
        if (!list) return;
        list.scrollBy({ left: dir * list.clientWidth });
    };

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

    // Opaque, not translucent: it sits on top of a tab, and a chevron with the
    // tab's label showing through it is two things in one place.
    const chevron =
        'absolute top-1/2 z-[2] flex h-11 w-11 -translate-y-1/2 items-center justify-center ' +
        'rounded-sm bg-surface text-ink-muted hover:text-ink';

    return (
        // The wrapper, not the tablist, is what a caller's `className` lands
        // on — the chevrons are positioned against it and must not be children
        // of `role="tablist"`, where a screen reader would read two buttons as
        // two tabs.
        <div className={`relative min-w-0 ${className}`}>
            {hint.start && (
                <button
                    type="button"
                    aria-label="Показати розділи ліворуч"
                    onClick={() => step(-1)}
                    className={`${chevron} left-px`}
                >
                    <ChevronLeft size={18} aria-hidden="true" />
                </button>
            )}
            {/* The tablist itself does not take focus -- and must not, under the ARIA APG
                pattern: focus lives on the active tab (roving tabindex below), and keydown
                bubbles up here from it. The rule does not know about this case. */}
            {/* eslint-disable-next-line jsx-a11y/interactive-supports-focus */}
            <div
                ref={listRef}
                role="tablist"
                aria-label={label}
                onKeyDown={onKeyDown}
                // No `scroll-smooth` here: `measure()` above moves `scrollLeft`
                // imperatively to reveal the active tab, and a smooth scroller
                // would animate that too — the strip would drift after every
                // mount. The chevrons ask for their own animation instead.
                className={`relative flex gap-1 ${
                    line ? 'border-b border-line' : 'rounded-md border border-line bg-surface p-1'
                } ${fill ? '' : 'overflow-x-auto scrollbar-hide'} ${hint.start ? 'pl-11' : ''} ${
                    hint.end ? 'pr-11' : ''
                }`}
            >
                {thumb && !line && (
                    <span
                        aria-hidden="true"
                        className="absolute top-1 bottom-1 left-0 rounded-sm bg-surface-raised shadow-1 transition-transform duration-200 ease-swift"
                        style={{ width: thumb.width, transform: `translateX(${thumb.left}px)` }}
                    />
                )}
                {/* «Р-27i»: the line's underline, one bar for the row. Placed by
                    `translateX` and sized by `scaleX` from a 1px base, so its
                    position AND its width travel on the compositor — nothing is
                    laid out (the pill above moves by transform and snaps its
                    width; the underline must not). Its box is the selected
                    tab's own border (`-bottom-px`, 2px): each tab keeps that
                    border as a transparent spacer, so the row keeps its height,
                    and until the first measure the selected tab still draws its
                    own. Inside the scroller, so under `scrollHint` it scrolls
                    with the tabs. No transition under reduced motion: it stands
                    in its new place on the first frame. */}
                {thumb && line && (
                    <span
                        aria-hidden="true"
                        data-testid="tab-underline"
                        className={`pointer-events-none absolute -bottom-px left-0 z-[1] h-0.5 w-px origin-left bg-accent ${
                            switched && !reduced ? 'mark-travel' : ''
                        }`}
                        style={{ transform: `translateX(${thumb.left}px) scaleX(${thumb.width})` }}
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
                            data-emphasis={tab.emphasis ? 'true' : undefined}
                            onClick={() => onChange(tab.id)}
                            {...(onIntent && {
                                onPointerEnter: () => onIntent(tab.id),
                                onFocus: () => onIntent(tab.id),
                                onTouchStart: () => onIntent(tab.id),
                            })}
                            // `min-h-11 md:min-h-0`: 44px wherever a finger is the
                            // pointer, and the desktop's own density above that —
                            // a director's tablist is read at arm's length with a
                            // mouse, and stretching every one of its ten tabs to
                            // thumb size there buys nothing and costs a line.
                            // `px-2` under `fill`: the two tabs are sharing a fixed
                            // rail, and 32px of horizontal padding each is what
                            // tipped «Присутні / Відсутні» over 240px in the first
                            // place. The 44px target is a height, and it is kept.
                            // `px-0.5` under `wrap`, below `md`: «Виробі-» is 46px
                            // of Inter and a sixth of a 360px dock is 52px, so
                            // 16px of padding is what made it overflow even on
                            // two lines (measured in Chromium, «В-27»).
                            className={`relative z-[1] flex ${wraps ? 'items-start' : 'items-center'} gap-2 font-semibold whitespace-nowrap transition-colors duration-100 ${
                                line
                                    ? `-mb-px min-h-11 border-b-2 text-[15px] ${
                                          selected && !thumb
                                              ? 'border-accent'
                                              : 'border-transparent'
                                      }`
                                    : `rounded-sm ${tab.emphasis ? 'text-base' : 'text-sm'}`
                            } ${
                                fill
                                    ? `min-w-0 basis-0 justify-center ${wraps ? 'px-0.5 md:px-2' : 'px-2'} ${
                                          tab.emphasis ? 'flex-[2]' : 'flex-1'
                                      }`
                                    : line
                                      ? 'shrink-0 px-3.5'
                                      : 'shrink-0 px-4'
                            } ${
                                line
                                    ? ''
                                    : size === 'lg'
                                      ? 'min-h-11 py-2.5'
                                      : 'min-h-11 py-2.5 md:min-h-0'
                            } ${
                                tab.emphasis
                                    ? 'bg-accent text-on-accent hover:bg-accent-hover'
                                    : selected
                                      ? 'text-ink'
                                      : 'text-ink-muted hover:text-ink'
                            }`}
                        >
                            {/* Under `fill` a label longer than its share ends in
                            an ellipsis instead of running under its neighbour:
                            «Стіл · Збирання 1» beside four other tabs on a
                            360px phone is the case that made it matter.
                            Under `wrap` the clip stays and the ellipsis goes:
                            the label wraps inside its share instead. */}
                            {wraps ? (
                                <span className="w-full min-w-0 overflow-hidden">{tab.label}</span>
                            ) : fill ? (
                                <span className="min-w-0 truncate">{tab.label}</span>
                            ) : (
                                tab.label
                            )}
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
            {hint.end && (
                <button
                    type="button"
                    aria-label="Показати розділи праворуч"
                    onClick={() => step(1)}
                    className={`${chevron} right-px`}
                >
                    <ChevronRight size={18} aria-hidden="true" />
                </button>
            )}
        </div>
    );
}

export function TabPanel({
    id,
    active,
    nested = false,
    className,
    children,
}: {
    id: string;
    active: string;
    /**
     * Inside a panel that already is the tab panel (the control panel's
     * `AppShell` draws `panel-{id}` round every section): a plain box with an
     * id of its own, so the page holds one `panel-{id}`, not two.
     */
    nested?: boolean;
    /** The panel's box's own layout (the board's full height). */
    className?: string;
    children: ReactNode;
}) {
    if (id !== active) return null;
    if (nested)
        return (
            <div id={`section-${id}`} className={className}>
                {children}
            </div>
        );
    return (
        <div
            role="tabpanel"
            id={`panel-${id}`}
            aria-labelledby={`tab-${id}`}
            tabIndex={0}
            className={className}
        >
            {children}
        </div>
    );
}
