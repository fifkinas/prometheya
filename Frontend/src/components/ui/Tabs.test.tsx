import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { Tabs } from './Tabs';

/**
 * The sliding pill, and the one thing that used to knock it off.
 *
 * The active tab's background is a single absolutely positioned element moved
 * with a transform, so its left and width are MEASURED — and a measurement is
 * only as good as the moment it is taken again. It was taken when the active
 * tab changed and when the row itself resized, and that missed the case the
 * owner photographed on 27.08.2026: the journal's tabs carry counts, clearing
 * the search box takes «Усі 12» to «Усі 139», the buttons widen, the row does
 * not — and the pill stayed the width and offset of the narrower row.
 *
 * jsdom reports 0 for every offset, so the geometry below is stubbed: a tab is
 * as wide as its text, and each one starts where the previous ended. Crude, but
 * it moves in the same direction the browser's does, which is all the pill
 * depends on.
 */

const CHAR = 8;
const PADDING = 20;

function widthOf(el: HTMLElement) {
    return PADDING + CHAR * (el.textContent ?? '').length;
}

// jsdom defines both on the prototype, so there is always something to put
// back — no branch here for a host that does not.
let originalWidth: PropertyDescriptor;
let originalLeft: PropertyDescriptor;

beforeEach(() => {
    originalWidth = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'offsetWidth')!;
    originalLeft = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'offsetLeft')!;

    Object.defineProperty(HTMLElement.prototype, 'offsetWidth', {
        configurable: true,
        get(this: HTMLElement) {
            return widthOf(this);
        },
    });
    Object.defineProperty(HTMLElement.prototype, 'offsetLeft', {
        configurable: true,
        get(this: HTMLElement) {
            let left = 0;
            for (const sibling of this.parentElement?.children ?? []) {
                if (sibling === this) break;
                if (sibling.getAttribute('role') === 'tab') left += widthOf(sibling as HTMLElement);
            }
            return left;
        },
    });
});

/**
 * The chevrons read three numbers and jsdom reports 0 for all three, so an
 * edge control that exists only while there is somewhere to scroll could
 * never appear here. This is the whole geometry they depend on.
 *
 * `scrollLeft` needs a setter as well as a getter: the effect moves the strip
 * by assignment to keep the active tab visible, and assigning to a
 * getter-only property throws in a module's strict mode.
 */
const SCROLL_PROPS = ['scrollWidth', 'clientWidth', 'scrollLeft'] as const;
type Geometry = Record<(typeof SCROLL_PROPS)[number], number>;

let restoreScroll: (() => void) | null = null;

function stubScroll(geometry: Geometry) {
    const saved = SCROLL_PROPS.map((name) => {
        const original = Object.getOwnPropertyDescriptor(Element.prototype, name)!;
        Object.defineProperty(Element.prototype, name, {
            configurable: true,
            get: () => geometry[name],
            set: () => {},
        });
        return [name, original] as const;
    });
    restoreScroll = () => {
        for (const [name, original] of saved) {
            Object.defineProperty(Element.prototype, name, original);
        }
    };
}

afterEach(() => {
    Object.defineProperty(HTMLElement.prototype, 'offsetWidth', originalWidth);
    Object.defineProperty(HTMLElement.prototype, 'offsetLeft', originalLeft);
    restoreScroll?.();
    restoreScroll = null;
});

/** The pill is the only aria-hidden span in the row. */
const pill = (container: HTMLElement) =>
    container.querySelector<HTMLElement>('[role="tablist"] > span[aria-hidden="true"]');

const journalTabs = (counts: [number, number, number]) => [
    { id: 'all', label: 'Усі', badge: counts[0] },
    { id: 'people', label: 'Люди', badge: counts[1] },
    { id: 'attendance', label: 'Явка', badge: counts[2] },
];

describe('Tabs', () => {
    it('sits on the active tab', () => {
        const { container } = render(
            <Tabs tabs={journalTabs([1, 1, 1])} active="people" onChange={() => {}} />,
        );

        const people = screen.getByRole('tab', { name: /Люди/ });
        expect(pill(container)).toHaveStyle({ width: `${people.offsetWidth}px` });
        expect(pill(container)?.style.transform).toBe(`translateX(${people.offsetLeft}px)`);
    });

    it('follows the counts when clearing a search widens every tab', () => {
        // The owner's screenshot: typing in the box narrows the badges, and
        // clearing it widens them again. Nothing about the tab the reader is
        // on has changed, so nothing used to re-measure.
        const { container, rerender } = render(
            <Tabs tabs={journalTabs([12, 3, 9])} active="attendance" onChange={() => {}} />,
        );
        const narrow = pill(container)?.style.transform;

        rerender(
            <Tabs tabs={journalTabs([139, 42, 97])} active="attendance" onChange={() => {}} />,
        );

        const attendance = screen.getByRole('tab', { name: /Явка/ });
        expect(pill(container)?.style.transform).not.toBe(narrow);
        expect(pill(container)?.style.transform).toBe(`translateX(${attendance.offsetLeft}px)`);
        expect(pill(container)).toHaveStyle({ width: `${attendance.offsetWidth}px` });
    });

    it('watches each tab and not only the row around them', () => {
        // The mechanism behind the test above, for the width changes React
        // does not know about: a font arriving, the strip being squeezed. The
        // row is full width and does not resize when a button inside it does.
        const observed: Element[] = [];
        const original = globalThis.ResizeObserver;
        globalThis.ResizeObserver = class implements ResizeObserver {
            observe(el: Element) {
                observed.push(el);
            }
            unobserve() {}
            disconnect() {}
        };

        try {
            render(<Tabs tabs={journalTabs([1, 2, 3])} active="all" onChange={() => {}} />);
        } finally {
            globalThis.ResizeObserver = original;
        }

        for (const name of [/Усі/, /Люди/, /Явка/]) {
            expect(observed).toContain(screen.getByRole('tab', { name }));
        }
    });

    it('moves to the tab that became active', () => {
        const { container, rerender } = render(
            <Tabs tabs={journalTabs([5, 5, 5])} active="all" onChange={() => {}} />,
        );
        expect(pill(container)?.style.transform).toBe('translateX(0px)');

        rerender(<Tabs tabs={journalTabs([5, 5, 5])} active="attendance" onChange={() => {}} />);

        const attendance = screen.getByRole('tab', { name: /Явка/ });
        expect(pill(container)?.style.transform).toBe(`translateX(${attendance.offsetLeft}px)`);
    });
});

/**
 * «Л-3»: the control panel's twelve sections at 360px. The row scrolls, and
 * before this nothing on screen said so — «Оплати», the last of them, was
 * reachable only by guessing that a swipe would move something.
 */
describe('the chevrons that say the row goes on', () => {
    const sections = [
        { id: 'main', label: 'Огляд' },
        { id: 'quality', label: 'Якість' },
        { id: 'people', label: 'Люди' },
        { id: 'payments', label: 'Оплати' },
    ];

    const strip = (props: { scrollHint?: boolean } = { scrollHint: true }) => (
        <Tabs tabs={sections} active="main" onChange={() => {}} {...props} />
    );

    const chevrons = () => screen.queryAllByRole('button', { name: /Показати розділи/ });

    it('draws none while the whole row is on screen', () => {
        stubScroll({ scrollWidth: 300, clientWidth: 300, scrollLeft: 0 });
        render(strip());
        expect(chevrons()).toHaveLength(0);
    });

    it('offers only the far edge from the start of the row', () => {
        stubScroll({ scrollWidth: 600, clientWidth: 300, scrollLeft: 0 });
        render(strip());

        expect(screen.getByRole('button', { name: 'Показати розділи праворуч' })).toBeVisible();
        expect(
            screen.queryByRole('button', { name: 'Показати розділи ліворуч' }),
        ).not.toBeInTheDocument();
    });

    it('drops a chevron once its own edge is reached', () => {
        stubScroll({ scrollWidth: 600, clientWidth: 300, scrollLeft: 300 });
        render(strip());

        expect(screen.getByRole('button', { name: 'Показати розділи ліворуч' })).toBeVisible();
        expect(
            screen.queryByRole('button', { name: 'Показати розділи праворуч' }),
        ).not.toBeInTheDocument();
    });

    it('leaves the tablist to the tabs', () => {
        // Inside `role="tablist"` a screen reader reads a button as a tab, so
        // two chevrons would be announced as two more sections.
        stubScroll({ scrollWidth: 600, clientWidth: 300, scrollLeft: 150 });
        render(strip());

        expect(chevrons()).toHaveLength(2);
        for (const chevron of chevrons()) {
            expect(chevron.closest('[role="tablist"]')).toBeNull();
        }
    });

    it('stays out of a row that did not ask for it', () => {
        stubScroll({ scrollWidth: 600, clientWidth: 300, scrollLeft: 0 });
        render(strip({ scrollHint: false }));
        expect(chevrons()).toHaveLength(0);
    });

    it('lands a caller’s className outside the row, where its margin belongs', () => {
        // The dossier passes `mb-4`, and the chevrons are positioned against
        // the element that carries it.
        render(<Tabs tabs={sections} active="main" onChange={() => {}} className="mb-4" />);

        const list = screen.getByRole('tablist');
        expect(list).not.toHaveClass('mb-4');
        expect(list.parentElement).toHaveClass('mb-4');
    });
});

/**
 * «Р-28» (P-19): on a phone the strip jumped back to the active tab while it
 * was being swiped. Swiped to the far end, the right chevron goes, its `pr-11`
 * goes with it, the row's content box grows, the observer fires, and
 * `measure()` saw «Огляд» outside the strip and threw the strip back to it.
 * Only a tab that became active may move the strip; a resize moves the pill
 * and nothing else.
 */
describe('the strip under a finger', () => {
    const sections = [
        { id: 'main', label: 'Огляд' },
        { id: 'quality', label: 'Якість' },
        { id: 'people', label: 'Люди' },
        { id: 'payments', label: 'Оплати' },
    ];

    let fire: (() => void) | null = null;
    let originalObserver: typeof ResizeObserver;
    const geometry = { scrollWidth: 600, clientWidth: 100, scrollLeft: 0 };
    const writes: number[] = [];

    beforeEach(() => {
        originalObserver = globalThis.ResizeObserver;
        globalThis.ResizeObserver = class implements ResizeObserver {
            constructor(callback: ResizeObserverCallback) {
                fire = () => callback([], this);
            }
            observe() {}
            unobserve() {}
            disconnect() {}
        };
        geometry.scrollLeft = 0;
        writes.length = 0;
        const saved = SCROLL_PROPS.map((name) => {
            const original = Object.getOwnPropertyDescriptor(Element.prototype, name)!;
            Object.defineProperty(Element.prototype, name, {
                configurable: true,
                get: () => geometry[name],
                set: (value: number) => {
                    if (name !== 'scrollLeft') return;
                    writes.push(value);
                    geometry.scrollLeft = value;
                },
            });
            return [name, original] as const;
        });
        restoreScroll = () => {
            for (const [name, original] of saved) {
                Object.defineProperty(Element.prototype, name, original);
            }
        };
    });

    afterEach(() => {
        globalThis.ResizeObserver = originalObserver;
        fire = null;
    });

    it('stays where the finger left it when only the size changed', () => {
        render(<Tabs tabs={sections} active="main" onChange={() => {}} scrollHint />);
        writes.length = 0;

        // Swiped well past «Огляд»; the chevron's padding resizes the row.
        geometry.scrollLeft = 200;
        fire?.();

        expect(writes).toEqual([]);
        expect(geometry.scrollLeft).toBe(200);
    });

    it('still brings a newly active tab into view', () => {
        const { rerender } = render(
            <Tabs tabs={sections} active="main" onChange={() => {}} scrollHint />,
        );
        geometry.scrollLeft = 0;
        writes.length = 0;

        rerender(<Tabs tabs={sections} active="payments" onChange={() => {}} scrollHint />);

        const payments = screen.getByRole('tab', { name: 'Оплати' });
        const ahead = payments.offsetLeft + payments.offsetWidth + 8 - geometry.clientWidth;
        expect(writes).toEqual([ahead]);

        // And a resize after that leaves it alone again.
        writes.length = 0;
        geometry.scrollLeft = 0;
        fire?.();
        expect(writes).toEqual([]);
    });
});

/**
 * «В-27»: under `fill` a label normally ends in an ellipsis; `wrap` lets it
 * take a second line instead, and lines the tabs up by their tops so a
 * one-line tab's icon sits level with a two-line tab's.
 */
describe('Tabs with wrap', () => {
    const tabs = [
        { id: 'a', label: 'Явка' },
        { id: 'b', label: 'Виробіток' },
    ];

    it('drops the ellipsis and aligns the tabs to the top', () => {
        render(<Tabs tabs={tabs} active="a" onChange={() => {}} fill wrap />);

        for (const tab of screen.getAllByRole('tab')) {
            expect(tab.querySelector('.truncate')).toBeNull();
            expect(tab).toHaveClass('items-start');
        }
    });

    it('keeps the one-line clip under fill alone', () => {
        render(<Tabs tabs={tabs} active="a" onChange={() => {}} fill />);

        for (const tab of screen.getAllByRole('tab')) {
            expect(tab.querySelector('.truncate')).not.toBeNull();
            expect(tab).toHaveClass('items-center');
        }
    });
});

/**
 * «Р-27i»: the `line` variant's underline is one bar that travels — placed by
 * `translateX`, sized by `scaleX` from a 1px base — instead of each tab's own
 * border jumping. Its box must be the active tab's, it must not slide in on
 * the first render, and under reduced motion it must stand in its new place
 * on the first frame.
 */
describe('the line underline', () => {
    const rowTabs = [
        { id: 'hours', label: 'Люди і години' },
        { id: 'output', label: 'Виробіток' },
        { id: 'defects', label: 'Брак' },
    ];

    /** The bar's box from its transform: [left, width]. */
    function barBox(): [number, number] {
        const transform = screen.getByTestId('tab-underline').style.transform;
        const match = /translateX\((-?[\d.]+)px\) scaleX\(([\d.]+)\)/.exec(transform);
        expect(match).not.toBeNull();
        return [Number(match?.[1]), Number(match?.[2])];
    }

    function expectOnTab(name: string) {
        const tab = screen.getByRole('tab', { name });
        const [left, width] = barBox();
        expect(Math.abs(left - tab.offsetLeft)).toBeLessThanOrEqual(1);
        expect(Math.abs(width - tab.offsetWidth)).toBeLessThanOrEqual(1);
    }

    let originalMatchMedia: typeof window.matchMedia;
    beforeEach(() => {
        originalMatchMedia = window.matchMedia;
    });
    afterEach(() => {
        window.matchMedia = originalMatchMedia;
    });

    function reduceMotion() {
        window.matchMedia = (query: string) => {
            const list = originalMatchMedia(query);
            Object.defineProperty(list, 'matches', {
                value: query.includes('prefers-reduced-motion'),
            });
            return list;
        };
    }

    it('sits on the active tab, and on the new one after a switch', () => {
        const { rerender } = render(
            <Tabs variant="line" tabs={rowTabs} active="hours" onChange={() => {}} />,
        );
        expectOnTab('Люди і години');

        rerender(<Tabs variant="line" tabs={rowTabs} active="defects" onChange={() => {}} />);
        expectOnTab('Брак');
    });

    it('carries no transition on the first render, and travels after a switch', () => {
        const { rerender } = render(
            <Tabs variant="line" tabs={rowTabs} active="output" onChange={() => {}} />,
        );
        expect(screen.getByTestId('tab-underline')).not.toHaveClass('mark-travel');

        rerender(<Tabs variant="line" tabs={rowTabs} active="hours" onChange={() => {}} />);
        expect(screen.getByTestId('tab-underline')).toHaveClass('mark-travel');
    });

    it('jumps under reduced motion: the first frame after the press is the settled one', () => {
        reduceMotion();
        const { rerender } = render(
            <Tabs variant="line" tabs={rowTabs} active="hours" onChange={() => {}} />,
        );
        rerender(<Tabs variant="line" tabs={rowTabs} active="defects" onChange={() => {}} />);

        const bar = screen.getByTestId('tab-underline');
        expect(bar).not.toHaveClass('mark-travel');
        expect(bar.style.transition).toBe('');
        expectOnTab('Брак');
    });

    it('leaves each tab its border as a transparent spacer once the bar is placed', () => {
        render(<Tabs variant="line" tabs={rowTabs} active="output" onChange={() => {}} />);
        for (const tab of screen.getAllByRole('tab')) {
            expect(tab).toHaveClass('border-b-2', 'border-transparent');
        }
    });

    it('draws no bar under the pill variant', () => {
        render(<Tabs tabs={rowTabs} active="output" onChange={() => {}} />);
        expect(screen.queryByTestId('tab-underline')).toBeNull();
    });

    it('tells the caller which tab is about to be pressed', () => {
        const asked: string[] = [];
        render(
            <Tabs
                variant="line"
                tabs={rowTabs}
                active="hours"
                onChange={() => {}}
                onIntent={(id) => asked.push(id)}
            />,
        );
        const output = screen.getByRole('tab', { name: 'Виробіток' });
        fireEvent.pointerEnter(output);
        fireEvent.focus(output);
        fireEvent.touchStart(screen.getByRole('tab', { name: 'Брак' }));
        expect(asked).toEqual(['output', 'output', 'defects']);
    });
});
