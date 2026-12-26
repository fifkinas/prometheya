import { render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { makeStationView } from '../stationFixtures';
import { readTablet } from '../useTabletBeat';
import DeskPerson from './DeskPerson';

vi.mock('../useStationBeat', () => ({ stationBeatKind: () => 'tablet' }));
vi.mock('../useTabletBeat', () => ({ readTablet: vi.fn() }));

const VIEW = makeStationView(
    { code: 'asm_1', station_kind: 'assembly' },
    {
        binding: {
            seat_id: 1051,
            worker_id: 51,
            full_name: 'Коваленко Олег',
            post_label: 'Збиральник',
            photo_version: null,
            bound_at: '2026-12-24T06:12:00Z',
        },
    },
);

function renderPerson(level: number, plugged: boolean | null) {
    vi.mocked(readTablet).mockResolvedValue({ battery: level, plugged } as Awaited<
        ReturnType<typeof readTablet>
    >);
    const nothing = () => undefined;
    return render(
        <DeskPerson
            view={VIEW}
            lastScan={null}
            clock="15:05"
            pane={null}
            onDefect={nothing}
            onDay={nothing}
            onCabinet={nothing}
            onPerson={nothing}
        />,
    );
}

/** «Р-27z-2»: the clock and the charge are one line in every column. */
describe('the clock and the charge of the desk', () => {
    beforeEach(() => vi.useRealTimers());
    afterEach(() => vi.clearAllMocks());

    it('off the cable: only the words after the comma give way, ending in «…»', async () => {
        renderPerson(75, false);
        const charge = await screen.findByTestId('desk-battery');
        expect(charge).toHaveTextContent('75 %, не заряджається');
        expect(charge).toHaveClass('min-w-0');
        expect(charge.parentElement).toHaveClass('whitespace-nowrap');

        expect(within(charge).getByText(/75 %/)).toHaveClass('shrink-0');
        expect(within(charge).getByText('не заряджається')).toHaveClass('truncate', 'min-w-0');
        expect(screen.getByText('15:05')).toHaveClass('shrink-0');
    });

    it('on the cable: the percent alone', async () => {
        renderPerson(80, true);
        const charge = await screen.findByTestId('desk-battery');
        expect(charge).toHaveTextContent(/^80 %$/);
    });
});
