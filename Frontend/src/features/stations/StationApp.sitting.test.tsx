import { QueryClientProvider, type QueryClient } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import {
    productionApi,
    type ScanResult,
    type BoundWorker,
    type StationView,
} from '@/api/production.api';
import { makeLabelRun } from '@/features/production/labelRunFixtures';
import type { ChannelListener } from '@/hooks/useStationChannel';
import { resetOutboxForTests } from './scanOutbox';
import StationApp from './StationApp';
import { makeQueryClient, makeScanResult, makeStationView } from './stationFixtures';

/**
 * «Р-27r» (P-176 D7): who sits at the table is part of the screen's identity.
 *
 * On 28.11.2026 a person refused twice left the table by taking another one;
 * the tablet kept the working screen with no code, and replayed the red card
 * when the next person sat down. Each case here is one change of occupant —
 * somebody → nobody, nobody → somebody, A → B — played the way the page
 * meets it: the station query answers a different binding.
 */

const channel = vi.hoisted(() => ({ listener: undefined as ChannelListener | undefined }));
vi.mock('@/hooks/useStationChannel', () => ({
    useStationChannel: (_t: string, _k: unknown, _on: boolean, listener?: ChannelListener) => {
        channel.listener = listener;
        return false;
    },
}));
const sound = vi.hoisted(() => ({ play: vi.fn() }));
vi.mock('./scanSound', () => ({ playScanSound: sound.play }));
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
    bound_at: '2026-11-28T15:15:19+00:00',
};
const B: BoundWorker = {
    seat_id: 1052,
    worker_id: 52,
    full_name: 'Пробна Ганна',
    post_label: 'Збиральник',
    photo_version: null,
    bound_at: '2026-11-28T15:18:35+00:00',
};

const DUPLICATE = 'Цей номер уже відсканований на цьому етапі о 17:13.';
const FREE = 'Стіл «Збірка 1» вільний';

/** The table as the server answers it with `binding` at it. */
function view(binding: BoundWorker | null, over: Partial<StationView> = {}): StationView {
    return makeStationView(
        { code: 'asm_1', station_kind: 'assembly', label_uk: 'Збірка 1' },
        {
            binding,
            current_battery: {
                id: 9,
                name: '16S2P Scooter',
                display_name: null,
                norm: 10,
                norm_weld: null,
            },
            ...over,
        },
    );
}

/** A's accepted pack, as the server answers it. */
function assembledBy(person: BoundWorker, serial: string): ScanResult {
    const base = makeScanResult(serial, 'assembled');
    return {
        ...base,
        event: {
            ...base.event,
            seat_id: person.seat_id,
            worker_id: person.worker_id,
            worker_name: person.full_name,
            workplace_code: 'asm_1',
            scanned_at: '2026-11-28T15:16:00+00:00',
        },
        credited: {
            seat_id: person.seat_id,
            worker_id: person.worker_id,
            full_name: person.full_name,
        },
        message: `Зараховано: ${person.full_name}.`,
    };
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

/** The occupant changes: the next answer of the station query says so. */
async function occupantBecomes(next: StationView) {
    current = next;
    await act(async () => {
        await client.invalidateQueries();
    });
}

/** The socket opens and the server draws the table's code. */
function serverDrawsCode() {
    act(() => channel.listener?.onOpen?.(() => undefined));
    act(() =>
        channel.listener?.onMessage?.({
            type: 'new_table_qr',
            session_id: 'code-sitting',
            workplace_code: 'asm_1',
            ttl: 60,
            refresh_ms: 30_000,
        }),
    );
}

async function scan(text: string): Promise<void> {
    for (const character of text) fireEvent.keyDown(document, { key: character });
    await act(async () => {
        fireEvent.keyDown(document, { key: 'Enter' });
        await Promise.resolve();
    });
}

const refusalCard = () => screen.queryByTestId('scan-flash');
const refusalStrip = () => screen.queryByTestId('refusal-text');
const runCard = () => screen.queryByRole('region', { name: 'Друк наклейок' });
const soundsOf = (kind: string) => sound.play.mock.calls.filter(([k]) => k === kind).length;

/** A sits; the page has drawn A's screen. */
async function aSits(over: Partial<StationView> = {}) {
    current = view(A, over);
    renderStation();
    await screen.findByText('Тестовенко Андрій');
    serverDrawsCode();
}

/** A is refused once: the red card, the strip, the refusing tone. */
async function aIsRefused() {
    vi.spyOn(productionApi, 'scan').mockRejectedValueOnce(new ApiError(409, { detail: DUPLICATE }));
    await scan('0000014431');
    expect(await screen.findByTestId('refusal-text')).toHaveTextContent(DUPLICATE);
    expect(refusalCard()).toHaveAttribute('data-tone', 'refused');
    expect(soundsOf('refused')).toBe(1);
}

describe('the station screen follows who sits («Р-27r»)', () => {
    beforeEach(() => {
        window.localStorage.clear();
        channel.listener = undefined;
        sound.play.mockReset();
        vi.spyOn(productionApi, 'getStation').mockImplementation(() => Promise.resolve(current));
        vi.spyOn(productionApi, 'pcBeat').mockResolvedValue({ command: null });
        vi.spyOn(productionApi, 'pcBeatUnseated').mockResolvedValue({ command: null });
        vi.spyOn(productionApi, 'getStationBatteries').mockResolvedValue([]);
        vi.spyOn(productionApi, 'getStationOrders').mockResolvedValue({ mode: 'both', orders: [] });
        vi.spyOn(productionApi, 'getUnitStates').mockResolvedValue([]);
        vi.spyOn(productionApi, 'getTableRun').mockResolvedValue(null);
    });

    afterEach(async () => {
        vi.useRealTimers();
        vi.restoreAllMocks();
        await resetOutboxForTests();
    });

    it('A → nobody: the free screen with the table code, and no last scan of A', async () => {
        vi.spyOn(productionApi, 'scan').mockResolvedValueOnce(assembledBy(A, '0000014430'));
        await aSits();
        await scan('0000014430');
        expect(await screen.findByTestId('scan-tile')).toHaveTextContent('14430');

        // The server still names A's pack as the table's last scan.
        await occupantBecomes(view(null, { last_scan: assembledBy(A, '0000014430').event }));

        expect(await screen.findByText(FREE)).toBeInTheDocument();
        expect(screen.getByRole('region', { name: 'Код столу' })).toBeInTheDocument();
        expect(screen.queryByTestId('scan-tile')).toBeNull();
        expect(screen.queryByText('Останнє сканування')).toBeNull();
        expect(screen.queryByText('Тестовенко Андрій')).toBeNull();
    });

    it('nobody → B after A’s refusal: no red card, no sound, B’s empty screen', async () => {
        await aSits();
        await aIsRefused();

        await occupantBecomes(view(null));
        expect(await screen.findByText(FREE)).toBeInTheDocument();
        expect(refusalCard()).toBeNull();
        expect(refusalStrip()).toBeNull();

        await occupantBecomes(view(B));
        expect(await screen.findByText('Пробна Ганна')).toBeInTheDocument();
        expect(refusalCard()).toBeNull();
        expect(refusalStrip()).toBeNull();
        expect(screen.queryByTestId('scan-tile')).toBeNull();
        expect(sound.play).toHaveBeenCalledTimes(1);
    });

    it('A → B directly: A’s refusal leaves with A, and nothing plays', async () => {
        await aSits();
        await aIsRefused();

        await occupantBecomes(view(B));

        expect(await screen.findByText('Пробна Ганна')).toBeInTheDocument();
        expect(screen.queryByText('Тестовенко Андрій')).toBeNull();
        expect(refusalCard()).toBeNull();
        expect(refusalStrip()).toBeNull();
        expect(sound.play).toHaveBeenCalledTimes(1);
    });

    it('A who sits back down is a new sitting: the old refusal does not return', async () => {
        await aSits();
        await aIsRefused();

        await occupantBecomes(view({ ...A, seat_id: 1053, bound_at: '2026-11-28T15:20:00+00:00' }));

        await screen.findByText('Тестовенко Андрій');
        expect(refusalCard()).toBeNull();
        expect(refusalStrip()).toBeNull();
    });

    it('an answer that arrives after its sender left is never shown or heard', async () => {
        let answer: (result: ScanResult) => void = () => undefined;
        vi.spyOn(productionApi, 'scan').mockReturnValueOnce(
            new Promise<ScanResult>((resolve) => {
                answer = resolve;
            }),
        );
        await aSits();
        await scan('0000014430');

        await occupantBecomes(view(B));
        await screen.findByText('Пробна Ганна');
        await act(async () => {
            answer(assembledBy(A, '0000014430'));
            await Promise.resolve();
        });

        expect(screen.queryByTestId('scan-tile')).toBeNull();
        expect(refusalCard()).toBeNull();
        expect(sound.play).not.toHaveBeenCalled();
    });

    it('a printing label run is the table’s: it survives A → nobody → B → A', async () => {
        const printing = makeLabelRun(['printed', 'sent', 'queued']);
        vi.spyOn(productionApi, 'getTableRun').mockResolvedValue(printing);
        vi.spyOn(productionApi, 'getLabelRun').mockResolvedValue(printing);
        await aSits();
        expect(await screen.findByRole('region', { name: 'Друк наклейок' })).toBeInTheDocument();

        await occupantBecomes(view(null));
        await screen.findByText('Друк наклейок', { exact: false });
        expect(runCard()).toBeInTheDocument();

        await occupantBecomes(view(B));
        await screen.findByText('Пробна Ганна');
        expect(runCard()).toBeInTheDocument();

        await occupantBecomes(view(A));
        await screen.findByText('Тестовенко Андрій');
        expect(runCard()).toBeInTheDocument();
    });

    it('a refusal of the CURRENT person still stands 8 s, through the polls of the same sitting', async () => {
        vi.useFakeTimers({ shouldAdvanceTime: true });
        await aSits();
        await aIsRefused();

        // The station query answers again with the same person: no change.
        await occupantBecomes(view(A));
        act(() => void vi.advanceTimersByTime(7_800));
        expect(refusalCard()).toHaveAttribute('data-tone', 'refused');

        act(() => void vi.advanceTimersByTime(400));
        expect(refusalCard()).toBeNull();
        // The strip stays until the next scan («Р-27p»).
        expect(refusalStrip()).toHaveTextContent(DUPLICATE);
    });

    it('a refusal of the CURRENT person goes on a touch', async () => {
        vi.useFakeTimers({ shouldAdvanceTime: true });
        await aSits();
        await aIsRefused();
        act(() => void vi.advanceTimersByTime(300));

        act(() => void window.dispatchEvent(new Event('pointerdown')));

        expect(refusalCard()).toBeNull();
        expect(refusalStrip()).toHaveTextContent(DUPLICATE);
    });
});

describe('the last-scan block is one block («Р-27s»)', () => {
    beforeEach(() => {
        window.localStorage.clear();
        sound.play.mockReset();
        vi.spyOn(productionApi, 'getStation').mockImplementation(() => Promise.resolve(current));
        vi.spyOn(productionApi, 'pcBeat').mockResolvedValue({ command: null });
        vi.spyOn(productionApi, 'pcBeatUnseated').mockResolvedValue({ command: null });
        vi.spyOn(productionApi, 'getStationBatteries').mockResolvedValue([]);
        vi.spyOn(productionApi, 'getStationOrders').mockResolvedValue({ mode: 'both', orders: [] });
        vi.spyOn(productionApi, 'getUnitStates').mockResolvedValue([]);
        vi.spyOn(productionApi, 'getTableRun').mockResolvedValue(null);
    });

    afterEach(async () => {
        vi.restoreAllMocks();
        await resetOutboxForTests();
    });

    it('two scans inside the transition time leave one last-scan block and one tile', async () => {
        vi.spyOn(productionApi, 'scan')
            .mockResolvedValueOnce(assembledBy(A, '0000014430'))
            .mockResolvedValueOnce(assembledBy(A, '0000014431'));
        await aSits();

        await scan('0000014430');
        await scan('0000014431');

        expect(await screen.findByTestId('scan-tile')).toHaveTextContent('14431');
        expect(screen.getAllByTestId('scan-tile')).toHaveLength(1);
        expect(screen.getAllByText('Останнє сканування')).toHaveLength(1);
    });
});
