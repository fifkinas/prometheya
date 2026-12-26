import { QueryClientProvider, type QueryClient } from '@tanstack/react-query';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import {
    productionApi,
    type BoundWorker,
    type StationDayFeed,
    type StationView,
} from '@/api/production.api';
import { resetOutboxForTests } from './scanOutbox';
import StationApp from './StationApp';
import { makeQueryClient, makeScanResult, makeStationView } from './stationFixtures';

/**
 * «Р-27w-1» (P-217 W1, W2, W9): the assembly desk is the frame of a held
 * assembly table on a screen lying on its side, and the frame's behaviour
 * is the screen's, mounted once whichever frame draws it.
 */

// «Р-27z-8» switched the desk off on 21.12.2026; these tests keep the desk
// itself proven for the day it is switched back on.
vi.mock('./desk/deskLayout', async (importOriginal) => ({
    ...(await importOriginal<typeof import('./desk/deskLayout')>()),
    ASSEMBLY_DESK_ON: true,
}));
vi.mock('@/hooks/useStationChannel', () => ({ useStationChannel: () => false }));
vi.mock('./scanSound', () => ({ playScanSound: vi.fn() }));
vi.mock('idb-keyval', async () => (await import('@/test/idbKeyvalMock')).memoryIdb());
vi.mock('@/features/catalog-media/ModelViewer', () => ({
    default: () => <div data-testid="model-viewer" />,
}));

const A: BoundWorker = {
    seat_id: 1051,
    worker_id: 51,
    full_name: 'Тестовенко Андрій',
    post_label: 'Збиральник',
    photo_version: null,
    bound_at: '2026-12-17T06:02:00+00:00',
};
const B: BoundWorker = { ...A, seat_id: 1052, worker_id: 52, full_name: 'Пробна Ганна' };

function view(binding: BoundWorker | null): StationView {
    return makeStationView(
        { code: 'asm_1', station_kind: 'assembly', label_uk: 'Збирання 1' },
        { binding },
    );
}

function feedOf(person: BoundWorker, first: string): StationDayFeed {
    return {
        seat_id: person.seat_id,
        person_id: person.worker_id,
        has_more: false,
        rows: [
            {
                at: '2026-12-17T09:52:00+00:00',
                until: null,
                kind: 'run',
                table_code: 'asm_1',
                other_table: false,
                count: 1,
                article: 'PRO-8S4P-21700-EVE50E-01',
                battery_name: null,
                first_number: first,
                last_number: first,
                reason: null,
            },
        ],
    };
}

/** The screen as a tablet lying on its side (or upright) reports it. */
function orientation(landscape: boolean) {
    Object.defineProperty(window, 'matchMedia', {
        writable: true,
        configurable: true,
        value: (query: string) => ({
            matches: landscape && query === '(orientation: landscape)',
            media: query,
            onchange: null,
            addEventListener: () => undefined,
            removeEventListener: () => undefined,
            addListener: () => undefined,
            removeListener: () => undefined,
            dispatchEvent: () => false,
        }),
    });
}

let client: QueryClient;
let current: StationView;

function renderStation() {
    client = makeQueryClient();
    return render(
        <QueryClientProvider client={client}>
            <MemoryRouter initialEntries={['/station/asm_1']}>
                <Routes>
                    <Route path="/station/:code" element={<StationApp />} />
                </Routes>
            </MemoryRouter>
        </QueryClientProvider>,
    );
}

async function occupantBecomes(next: StationView) {
    current = next;
    await act(async () => {
        await client.invalidateQueries({ queryKey: ['production', 'station'] });
    });
}

async function scan(text: string): Promise<void> {
    for (const character of text) fireEvent.keyDown(document, { key: character });
    await act(async () => {
        fireEvent.keyDown(document, { key: 'Enter' });
        await Promise.resolve();
    });
}

const desk = () => screen.queryByTestId('station-desk');
const dayPane = () => screen.queryByRole('heading', { level: 2, name: 'Мій день' });

describe('the assembly desk («Р-27w-1»)', () => {
    const matchMedia = window.matchMedia;

    beforeEach(() => {
        window.localStorage.clear();
        orientation(true);
        vi.spyOn(productionApi, 'getStation').mockImplementation(() => Promise.resolve(current));
        vi.spyOn(productionApi, 'pcBeat').mockResolvedValue({ command: null });
        vi.spyOn(productionApi, 'pcBeatUnseated').mockResolvedValue({ command: null });
        vi.spyOn(productionApi, 'getStationBatteries').mockResolvedValue([]);
        vi.spyOn(productionApi, 'getStationOrders').mockResolvedValue({ mode: 'both', orders: [] });
        vi.spyOn(productionApi, 'getUnitStates').mockResolvedValue([]);
        vi.spyOn(productionApi, 'getTableRun').mockResolvedValue(null);
        vi.spyOn(productionApi, 'getTableLabels').mockRejectedValue(new ApiError(404, null));
        vi.spyOn(productionApi, 'getDefectReasons').mockResolvedValue({ reasons: [], stages: [] });
        vi.spyOn(productionApi, 'getStationDay').mockImplementation(() =>
            Promise.resolve(
                feedOf(current.binding ?? A, current.binding === B ? '0000003001' : '0000002873'),
            ),
        );
    });

    afterEach(async () => {
        Object.defineProperty(window, 'matchMedia', { writable: true, value: matchMedia });
        vi.restoreAllMocks();
        await resetOutboxForTests();
    });

    it('takes the screen of a held assembly table lying on its side, with no edge tab', async () => {
        current = view(A);
        renderStation();
        expect(await screen.findByTestId('station-desk')).toBeInTheDocument();
        // One «Інструкції», the desk header's; the edge tab is today's frame's.
        expect(screen.getAllByRole('button', { name: 'Інструкції' })).toHaveLength(1);
        expect(screen.getByRole('button', { name: 'Інструкції' })).toHaveAttribute(
            'data-help-toggle',
        );
        expect(screen.getByRole('heading', { level: 1, name: 'Збирання 1' })).toBeInTheDocument();
        const person = screen.getByTestId('station-person');
        expect(within(person).getByText('Тестовенко')).toBeInTheDocument();
        expect(within(person).getByRole('button', { name: 'Змінити людину' })).toBeInTheDocument();
    });

    it('keeps today’s frame upright, and at a free table', async () => {
        orientation(false);
        current = view(A);
        const upright = renderStation();
        expect(await screen.findByText('Тестовенко Андрій')).toBeInTheDocument();
        expect(desk()).toBeNull();
        upright.unmount();

        orientation(true);
        current = view(null);
        renderStation();
        expect(await screen.findByText('Стіл «Збирання 1» вільний')).toBeInTheDocument();
        expect(desk()).toBeNull();
    });

    it('beats once across the frame switch: the frame’s behaviour is mounted once', async () => {
        current = view(null);
        renderStation();
        await screen.findByText('Стіл «Збирання 1» вільний');
        await act(async () => {
            await Promise.resolve();
        });
        const beats = vi.mocked(productionApi.pcBeat).mock.calls.length;
        expect(beats).toBe(1);

        await occupantBecomes(view(A));
        expect(await screen.findByTestId('station-desk')).toBeInTheDocument();
        await occupantBecomes(view(null));
        expect(await screen.findByText('Стіл «Збирання 1» вільний')).toBeInTheDocument();
        expect(vi.mocked(productionApi.pcBeat).mock.calls.length).toBe(beats);
    });

    it('«Р-27z-5»: «Змінити людину» and the two windows it opens enter with motion', async () => {
        current = view(A);
        renderStation();
        fireEvent.click(await screen.findByRole('button', { name: 'Змінити людину' }));
        const pane = screen.getByTestId('desk-person-pane');
        expect(pane).toHaveClass('panel-enter-right');
        expect(pane).toHaveAttribute('data-station-motion');

        fireEvent.click(within(pane).getByRole('button', { name: /^Увійти паролем/ }));
        const login = await screen.findByRole('dialog');
        expect(login).toHaveClass('dialog-in');
        expect(login).toHaveAttribute('data-station-motion');
    });

    it('W9: a scan closes «Мій день»', async () => {
        vi.spyOn(productionApi, 'scan').mockResolvedValue(
            makeScanResult('0000014430', 'assembled'),
        );
        current = view(A);
        renderStation();
        fireEvent.click(await screen.findByRole('button', { name: 'Мій день' }));
        expect(await screen.findByText('Друк № 2873')).toBeInTheDocument();
        expect(dayPane()).toBeInTheDocument();

        await scan('0000014430');
        expect(dayPane()).toBeNull();
    });

    it('A → B: the day pane closes, and B’s day never shows A’s rows', async () => {
        current = view(A);
        renderStation();
        fireEvent.click(await screen.findByRole('button', { name: 'Мій день' }));
        expect(await screen.findByText('Друк № 2873')).toBeInTheDocument();

        await occupantBecomes(view(B));
        expect(await screen.findByText('Пробна')).toBeInTheDocument();
        expect(dayPane()).toBeNull();
        expect(screen.queryByText('Друк № 2873')).toBeNull();

        fireEvent.click(screen.getByRole('button', { name: 'Мій день' }));
        expect(screen.queryByText('Друк № 2873')).toBeNull();
        expect(await screen.findByText('Друк № 3001')).toBeInTheDocument();
        expect(screen.queryByText('Друк № 2873')).toBeNull();
    });
});
