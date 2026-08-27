import { render, screen } from '@testing-library/react';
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

afterEach(() => {
    Object.defineProperty(HTMLElement.prototype, 'offsetWidth', originalWidth);
    Object.defineProperty(HTMLElement.prototype, 'offsetLeft', originalLeft);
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
