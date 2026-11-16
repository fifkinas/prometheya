import { lazy, type ComponentType } from 'react';
import { act, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { PanelSuspense, PanelWait } from './PanelSkeleton';
import { PANEL_SECTIONS } from './sections';

/**
 * «Р-27i», m2: no skeleton under 180 ms of waiting; once shown, at least
 * 320 ms; the shape the registry names, so the height holds.
 */

const skeleton = () => screen.getByTestId('panel-skeleton');

describe('The shaped skeleton of a data wait', () => {
    beforeEach(() => vi.useFakeTimers());
    afterEach(() => vi.useRealTimers());

    const wait = (waiting: boolean) => (
        <PanelWait waiting={waiting} shape="form">
            {() => <p>screen</p>}
        </PanelWait>
    );

    it('holds the box but paints nothing for the first 180 ms', () => {
        render(wait(true));
        act(() => {
            vi.advanceTimersByTime(179);
        });
        expect(skeleton()).toHaveAttribute('data-visible', 'false');
        expect(skeleton()).toHaveClass('invisible');
        expect(skeleton()).toHaveAttribute('data-shape', 'form');
    });

    it('never shows a skeleton when the answer lands inside 180 ms', () => {
        const { rerender } = render(wait(true));
        act(() => {
            vi.advanceTimersByTime(120);
        });
        rerender(wait(false));
        expect(screen.getByText('screen')).toBeInTheDocument();
        expect(screen.queryByTestId('panel-skeleton')).toBeNull();
    });

    it('keeps a shown skeleton 320 ms even when the answer lands at once', () => {
        const { rerender } = render(wait(true));
        act(() => {
            vi.advanceTimersByTime(180);
        });
        expect(skeleton()).toHaveAttribute('data-visible', 'true');

        rerender(wait(false));
        act(() => {
            vi.advanceTimersByTime(319);
        });
        expect(screen.queryByText('screen')).toBeNull();
        act(() => {
            vi.advanceTimersByTime(1);
        });
        expect(screen.getByText('screen')).toBeInTheDocument();
    });

    it('never pulses: nothing in it loops', () => {
        render(wait(true));
        act(() => {
            vi.advanceTimersByTime(200);
        });
        expect(skeleton().querySelector('.animate-pulse')).toBeNull();
    });
});

describe('The content area’s boundary for a lazy screen', () => {
    beforeEach(() => vi.useFakeTimers());
    afterEach(() => vi.useRealTimers());

    function lazyScreen() {
        let arrive: (module: { default: ComponentType }) => void = () => undefined;
        const Screen = lazy(
            () =>
                new Promise<{ default: ComponentType }>((resolve) => {
                    arrive = resolve;
                }),
        );
        return { Screen, arrive: () => arrive({ default: () => <p>screen</p> }) };
    }

    it('keeps the skeleton its 320 ms when the chunk lands just after it showed', async () => {
        const { Screen, arrive } = lazyScreen();
        render(
            <PanelSuspense shape="table">
                <Screen />
            </PanelSuspense>,
        );
        expect(skeleton()).toHaveAttribute('data-visible', 'false');

        await act(async () => {
            vi.advanceTimersByTime(180);
            await Promise.resolve();
        });
        expect(skeleton()).toHaveAttribute('data-visible', 'true');

        await act(async () => {
            arrive();
            await vi.advanceTimersByTimeAsync(40);
        });
        expect(screen.queryByText('screen')).toBeNull();

        await act(async () => {
            await vi.advanceTimersByTimeAsync(300);
        });
        expect(screen.getByText('screen')).toBeInTheDocument();
    });

    it('shows no skeleton at all for a chunk that lands inside 180 ms', async () => {
        const { Screen, arrive } = lazyScreen();
        render(
            <PanelSuspense shape="cards">
                <Screen />
            </PanelSuspense>,
        );
        await act(async () => {
            await vi.advanceTimersByTimeAsync(60);
            arrive();
            await vi.advanceTimersByTimeAsync(0);
        });
        expect(screen.getByText('screen')).toBeInTheDocument();
        expect(screen.queryByTestId('panel-skeleton')).toBeNull();
    });
});

describe('The registry names a shape for every tab', () => {
    it('gives each tab one of the three shapes', () => {
        const shapes = PANEL_SECTIONS.flatMap((section) => section.tabs.map((tab) => tab.skeleton));
        expect(shapes.length).toBeGreaterThan(0);
        expect(new Set(shapes)).toEqual(new Set(['table', 'cards', 'form']));
    });
});
