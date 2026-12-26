import { QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { BoundWorker } from '@/api/production.api';

import { useStationChrome } from './stationChrome';
import { makeQueryClient, makeStationView } from './stationFixtures';

vi.mock('./useStationBeat', () => ({
    stationBeatKind: () => 'page',
    useStationBeat: () => null,
}));

const NAMED: BoundWorker = {
    seat_id: 1051,
    worker_id: 51,
    full_name: 'Коваленко Олег',
    post_label: 'Зварник',
    photo_version: null,
    bound_at: '2026-12-24T06:12:00Z',
};
/** Two hidden people one after the other: no id tells them apart («Ж-15c»). */
const MASKED: BoundWorker = {
    seat_id: 1052,
    worker_id: null,
    full_name: 'приховано',
    post_label: null,
    photo_version: null,
    bound_at: '2026-12-24T09:00:00Z',
};
const NEXT_MASKED: BoundWorker = { ...MASKED, seat_id: 1053 };

function renderChrome(first: BoundWorker | null) {
    const client = makeQueryClient();
    return renderHook(
        ({ binding }: { binding: BoundWorker | null }) =>
            useStationChrome({
                code: 'weld_1',
                view: makeStationView({}, { binding }),
                isLive: true,
                isError: false,
                updatedAt: undefined,
            }),
        {
            initialProps: { binding: first },
            wrapper: ({ children }) => (
                <QueryClientProvider client={client}>{children}</QueryClientProvider>
            ),
        },
    );
}

describe('the cabinet belongs to one sitting', () => {
    it.each([
        ['a named person', NAMED],
        ['a masked person', MASKED],
    ])('opens for %s and stays open while they sit', (_who, binding) => {
        const { result, rerender } = renderChrome(binding);
        expect(result.current.cabinetOpen).toBe(false);

        act(() => result.current.openCabinet());
        expect(result.current.cabinetOpen).toBe(true);
        rerender({ binding: { ...binding } });
        expect(result.current.cabinetOpen).toBe(true);
    });

    it('closes by itself for the next person, a masked one after a masked one too', () => {
        const { result, rerender } = renderChrome(MASKED);
        act(() => result.current.openCabinet());

        rerender({ binding: NEXT_MASKED });
        expect(result.current.cabinetOpen).toBe(false);
        rerender({ binding: null });
        expect(result.current.cabinetOpen).toBe(false);
    });
});
