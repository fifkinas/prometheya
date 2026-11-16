import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import PanelDock, { type DockSection } from './PanelDock';
import PanelNav from './PanelNav';
import { openSections, tabPath } from './sections';

/**
 * «Р-27i», m3: the rail's highlight and the dock's pill are each ONE mark that
 * travels to the open section, instead of one entry's fill going out and
 * another's coming on.
 *
 * jsdom lays nothing out, so each entry's box is stubbed from its place in
 * its list: entries stand 50px apart down the rail and 80px apart along the
 * dock. Crude, but it is the geometry the mark is placed from.
 */

const ROW = 50;
const SLOT = 80;

/** Where an entry stands among its list's entries (the mark itself excluded). */
function indexAmongEntries(el: HTMLElement): number {
    const entry = el.closest('a, button') ?? el;
    const list = entry.parentElement;
    if (!list) return 0;
    return [...list.children].filter((child) => child.matches('a, button')).indexOf(entry);
}

let saved: [string, PropertyDescriptor][] = [];
beforeEach(() => {
    const props: Record<string, (el: HTMLElement) => number> = {
        offsetTop: (el) =>
            el.matches('a') && el.closest('aside') ? indexAmongEntries(el) * ROW : 6,
        offsetLeft: (el) =>
            el.closest('[data-testid="panel-dock"]') ? indexAmongEntries(el) * SLOT : 0,
        offsetWidth: (el) => (el.closest('[data-testid="panel-dock"]') ? 56 : 200),
        offsetHeight: (el) => (el.closest('[data-testid="panel-dock"]') ? 30 : 40),
    };
    saved = Object.keys(props).map((name) => [
        name,
        Object.getOwnPropertyDescriptor(HTMLElement.prototype, name)!,
    ]);
    for (const [name, read] of Object.entries(props)) {
        Object.defineProperty(HTMLElement.prototype, name, {
            configurable: true,
            get(this: HTMLElement) {
                return read(this);
            },
        });
    }
});
afterEach(() => {
    for (const [name, descriptor] of saved) {
        Object.defineProperty(HTMLElement.prototype, name, descriptor);
    }
});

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

const DIRECTOR = {
    permissions: [
        'access_control_panel',
        'view_all_logs',
        'view_production',
        'manage_production',
        'submit_reports',
        'print_labels',
        'register_workers',
        'manage_orders',
        'view_warehouse',
        'manage_system',
    ],
    allowed: null,
    rank: 6,
};

const sections: DockSection[] = openSections(DIRECTOR).map((section) => ({
    id: section.id,
    label: section.label,
    icon: section.icon,
    to: tabPath(section.path, section.tabs[0]!.key),
}));

/** The mark's translate, as [x, y]. */
function translateOf(mark: HTMLElement): [number, number] {
    const match = /translate\((-?[\d.]+)px, (-?[\d.]+)px\)/.exec(mark.style.transform);
    expect(match).not.toBeNull();
    return [Number(match?.[1]), Number(match?.[2])];
}

describe('the rail’s mark', () => {
    const nav = (active: string) => (
        <MemoryRouter>
            <PanelNav sections={sections} active={active} />
        </MemoryRouter>
    );

    it('covers the open section’s row, and the row draws no fill of its own', () => {
        render(nav('sec-people'));
        const mark = screen.getByTestId('panel-nav-mark');
        const people = screen.getByRole('link', { current: 'page' });
        expect(translateOf(mark)).toEqual([0, indexAmongEntries(people) * ROW]);
        expect(mark).toHaveStyle({ width: '200px', height: '40px' });
        expect(people.className).not.toMatch(/(^| )bg-surface-hover/);
    });

    it('stands still on the first render and travels after a switch', () => {
        const { rerender } = render(nav('sec-overview'));
        expect(screen.getByTestId('panel-nav-mark')).not.toHaveClass('mark-travel');

        rerender(nav('sec-warehouse'));
        const mark = screen.getByTestId('panel-nav-mark');
        expect(mark).toHaveClass('mark-travel');
        const warehouse = screen.getByRole('link', { current: 'page' });
        expect(translateOf(mark)[1]).toBe(indexAmongEntries(warehouse) * ROW);
    });

    it('jumps under reduced motion: the first frame after the press is the settled one', () => {
        reduceMotion();
        const { rerender } = render(nav('sec-overview'));
        rerender(nav('sec-warehouse'));
        const mark = screen.getByTestId('panel-nav-mark');
        expect(mark).not.toHaveClass('mark-travel');
        const warehouse = screen.getByRole('link', { current: 'page' });
        expect(translateOf(mark)[1]).toBe(indexAmongEntries(warehouse) * ROW);
    });

    it('draws no mark on the door, where nothing is open', () => {
        render(nav(''));
        expect(screen.queryByTestId('panel-nav-mark')).toBeNull();
    });

    it('tells the shell which section is about to be opened', () => {
        const asked: string[] = [];
        render(
            <MemoryRouter>
                <PanelNav
                    sections={sections}
                    active="sec-overview"
                    onIntent={(id) => asked.push(id)}
                />
            </MemoryRouter>,
        );
        const nav = screen.getByRole('navigation', { name: 'Розділи панелі' });
        const [, second] = within(nav).getAllByRole('link');
        if (second) {
            fireEvent.pointerEnter(second);
            fireEvent.touchStart(second);
        }
        expect(asked).toEqual([sections[1]!.id, sections[1]!.id]);
    });
});

describe('the dock’s mark', () => {
    const dock = (active: string) => (
        <MemoryRouter>
            <PanelDock sections={sections} active={active} />
        </MemoryRouter>
    );

    it('covers the open section’s pill, and travels along the dock after a switch', () => {
        const { rerender } = render(dock('sec-overview'));
        const first = screen.getByTestId('panel-dock-mark');
        expect(first).not.toHaveClass('mark-travel');
        expect(translateOf(first)[0]).toBe(0);

        rerender(dock('sec-people'));
        const mark = screen.getByTestId('panel-dock-mark');
        expect(mark).toHaveClass('mark-travel');
        const people = screen.getByRole('link', { current: 'page' });
        expect(translateOf(mark)[0]).toBe(indexAmongEntries(people) * SLOT);
        expect(mark).toHaveStyle({ width: '56px', height: '30px' });
    });

    it('goes to «Ще» when the open section lives in the sheet', () => {
        render(dock('sec-warehouse'));
        const more = screen.getByRole('button', { name: /Ще/ });
        expect(translateOf(screen.getByTestId('panel-dock-mark'))[0]).toBe(
            indexAmongEntries(more) * SLOT,
        );
    });

    it('jumps under reduced motion', () => {
        reduceMotion();
        const { rerender } = render(dock('sec-overview'));
        rerender(dock('sec-people'));
        expect(screen.getByTestId('panel-dock-mark')).not.toHaveClass('mark-travel');
    });
});
