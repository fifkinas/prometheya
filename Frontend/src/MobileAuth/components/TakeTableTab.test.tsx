/**
 * «Стіл» for a person at no table («П-10», 26.09.2026): three doors onto one bind.
 *
 * The code door and the list take a table through `useTakeTable`, so the
 * sticker page's rule holds here too: a person is never offered to push a
 * colleague off a table before the colleague is named. The camera's own cases
 * are in `QrScanner.test.tsx`; here the camera is only the button that opens it.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { authApi, type MyTables, type TakeableTable } from '@/api/authService';
import { ApiError } from '@/api/client';
import { productionApi } from '@/api/production.api';
import type { BindResult, BoundWorker, HallItem, Workplace } from '@/api/production.api';
import { CAMERA_UNAVAILABLE } from '@/features/workplace/cameraCopy';
import { SCANNED_A_UNIT } from '@/features/workplace/scannedCode';

import { TakeTableTab } from './TakeTableTab';

vi.mock('@/api/authService', () => ({
    authApi: { getMyTables: vi.fn() },
}));

vi.mock('@/api/production.api', () => ({
    productionApi: { getWorkplaceForPhone: vi.fn(), bind: vi.fn(), release: vi.fn() },
}));

const FLOOR_PROOF = 'Спочатку відскануйте код зі столу - так завод бачить, що ви тут';

function table(
    overrides: Partial<TakeableTable> & Pick<TakeableTable, 'id' | 'code'>,
): TakeableTable {
    return {
        label_uk: `Стіл ${overrides.code}`,
        station_kind: 'welding',
        is_active: true,
        occupant: null,
        may_take: true,
        refusal: null,
        allowed_posts_labels: [],
        on_plan: false,
        ...overrides,
    };
}

const zone = (id: string, letter: string, label: string, x: number): HallItem => ({
    id,
    kind: 'zone',
    x,
    y: 0,
    w: 400,
    h: 400,
    z: 0,
    payload: { label, letter },
});

const placed = (workplaceId: number, x: number): HallItem => ({
    id: `wp-${workplaceId}`,
    kind: 'workplace',
    x,
    y: 40,
    w: 40,
    h: 40,
    z: 2,
    payload: { workplace_id: workplaceId },
});

const WELD_FREE = table({ id: 1, code: 'w1_1', label_uk: 'Зварка 1_1', on_plan: true });
const WELD_TAKEN = table({
    id: 2,
    code: 'w1_2',
    label_uk: 'Зварка 1_2',
    on_plan: true,
    occupant: {
        seat_id: 1077,
        worker_id: 77,
        full_name: 'Петренко Олена',
        bound_at: '2026-09-26T05:12:00Z',
    },
});
const SOLDER = table({
    id: 3,
    code: 's1_1',
    label_uk: 'Пайка 1_1',
    station_kind: 'soldering',
    on_plan: true,
});
const CLOSED = table({
    id: 4,
    code: 's1_2',
    label_uk: 'Пайка 1_2',
    station_kind: 'soldering',
    on_plan: true,
    may_take: false,
    refusal: 'За столом «Пайка 1_2» працюють лише: Паяльщик.',
});
const SWITCHED_OFF = table({
    id: 5,
    code: 's1_3',
    label_uk: 'Пайка 1_3',
    is_active: false,
    may_take: false,
    refusal: 'Стіл «Пайка 1_3» вимкнено.',
});

const ANSWER: MyTables = {
    tables: [SOLDER, CLOSED, WELD_TAKEN, WELD_FREE, SWITCHED_OFF],
    plan: {
        version: 2,
        items: [
            zone('zone-s', 's', 'Пайка', 0),
            zone('zone-w', 'w', 'Зварка', 500),
            placed(1, 540),
            placed(2, 600),
            placed(3, 40),
            placed(4, 100),
        ],
    },
    home_letter: 'w',
};

const PLACE: Workplace = {
    id: 2,
    code: 'w1_2',
    station_kind: 'welding',
    label_uk: 'Зварка 1_2',
    is_active: true,
    first_on_at: null,
    can_delete: false,
    allowed_posts: null,
};

const COLLEAGUE: BoundWorker = {
    seat_id: 1077,
    worker_id: 77,
    full_name: 'Петренко Олена',
    post_label: 'Зварниця',
    photo_version: null,
    bound_at: '2026-09-26T05:12:00Z',
};

const ME: BoundWorker = {
    ...COLLEAGUE,
    seat_id: 1042,
    worker_id: 42,
    full_name: 'Тест Людина',
};

const BOUND: BindResult = {
    result: 'bound',
    binding: ME,
    workplace: PLACE,
    occupant: null,
    moved_from: null,
};

function renderTab() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    render(
        <QueryClientProvider client={queryClient}>
            <MemoryRouter initialEntries={['/cabinet']}>
                <Routes>
                    <Route path="/cabinet" element={<TakeTableTab workerId={42} />} />
                    <Route path="/" element={<p>login page</p>} />
                </Routes>
            </MemoryRouter>
        </QueryClientProvider>,
    );
    return queryClient;
}

const originalMedia = Object.getOwnPropertyDescriptor(navigator, 'mediaDevices');

beforeEach(() => {
    vi.mocked(authApi.getMyTables).mockResolvedValue(ANSWER);
    vi.mocked(productionApi.getWorkplaceForPhone).mockResolvedValue({
        workplace: { ...PLACE, id: 1, code: 'w1_1', label_uk: 'Зварка 1_1' },
        occupant: null,
        own_binding: null,
        plan: null,
    });
    vi.mocked(productionApi.bind).mockResolvedValue(BOUND);
    Object.defineProperty(navigator, 'mediaDevices', {
        configurable: true,
        value: { getUserMedia: vi.fn() },
    });
});

afterEach(() => {
    vi.clearAllMocks();
    if (originalMedia) Object.defineProperty(navigator, 'mediaDevices', originalMedia);
    else Reflect.deleteProperty(navigator, 'mediaDevices');
});

describe('TakeTableTab', () => {
    it('takes a table by its typed code, read first and then bound', async () => {
        renderTab();

        fireEvent.change(await screen.findByLabelText('Код столу'), { target: { value: 'W1_1' } });
        fireEvent.click(screen.getByRole('button', { name: 'Зайняти стіл' }));

        await waitFor(() => expect(productionApi.bind).toHaveBeenCalledWith('w1_1', undefined));
        expect(productionApi.getWorkplaceForPhone).toHaveBeenCalledWith('w1_1');
    });

    it('answers a typed code with a wrong character with the code rule, and binds nothing', async () => {
        renderTab();

        fireEvent.change(await screen.findByLabelText('Код столу'), { target: { value: 'w1-1' } });
        fireEvent.click(screen.getByRole('button', { name: 'Зайняти стіл' }));

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Код столу - латиниця, цифри й підкреслення, до 16 символів',
        );
        expect(productionApi.getWorkplaceForPhone).not.toHaveBeenCalled();
        expect(productionApi.bind).not.toHaveBeenCalled();
    });

    it('says a code that is not a table is not one, in the server’s words', async () => {
        vi.mocked(productionApi.getWorkplaceForPhone).mockRejectedValue(
            new ApiError(404, { detail: 'Стіл «x9» не знайдено. Перевірте QR на столі.' }),
        );
        renderTab();

        fireEvent.change(await screen.findByLabelText('Код столу'), { target: { value: 'x9' } });
        fireEvent.click(screen.getByRole('button', { name: 'Зайняти стіл' }));

        expect(await screen.findByRole('alert')).toHaveTextContent('Стіл «x9» не знайдено.');
        expect(productionApi.bind).not.toHaveBeenCalled();
    });

    it('names the colleague at the table before it offers to take it', async () => {
        vi.mocked(productionApi.getWorkplaceForPhone).mockResolvedValue({
            workplace: PLACE,
            occupant: COLLEAGUE,
            own_binding: null,
            plan: null,
        });
        renderTab();

        fireEvent.change(await screen.findByLabelText('Код столу'), { target: { value: 'w1_2' } });
        fireEvent.click(screen.getByRole('button', { name: 'Зайняти стіл' }));

        const dialog = await screen.findByRole('dialog');
        expect(within(dialog).getByText('Петренко Олена')).toBeInTheDocument();
        expect(productionApi.bind).not.toHaveBeenCalled();

        fireEvent.click(within(dialog).getByRole('button', { name: 'Пересісти сюди' }));
        // The sitting shown travels with the request.
        await waitFor(() =>
            expect(productionApi.bind).toHaveBeenCalledWith('w1_2', true, COLLEAGUE.seat_id),
        );
    });

    it('opens the person’s own zone first and keeps the others folded, never hidden', async () => {
        renderTab();

        const weld = await screen.findByRole('button', { name: /Зварка\s*w/ });
        const solder = screen.getByRole('button', { name: /Пайка\s*s/ });
        expect(weld).toHaveAttribute('aria-expanded', 'true');
        expect(solder).toHaveAttribute('aria-expanded', 'false');
        // First on the page: the welder came for a welding bench.
        expect(
            weld.compareDocumentPosition(solder) & Node.DOCUMENT_POSITION_FOLLOWING,
        ).toBeTruthy();

        // Free first, then the occupied one with the name.
        const rows = screen.getAllByRole('button', { name: /^Зайняти стіл Зварка/ });
        expect(rows.map((row) => row.getAttribute('aria-label'))).toEqual([
            'Зайняти стіл Зварка 1_1',
            'Зайняти стіл Зварка 1_2',
        ]);
        expect(screen.getByText(/Зараз за столом: Петренко Олена/)).toBeInTheDocument();
    });

    it('leaves a switched-off table out of the list and says why a closed one is closed', async () => {
        renderTab();

        fireEvent.click(await screen.findByRole('button', { name: /Пайка\s*s/ }));

        expect(screen.queryByText('Пайка 1_3')).toBeNull();
        const closed = screen.getByRole('button', { name: /Пайка 1_2/ });
        expect(within(closed).getByText('Недоступний')).toBeInTheDocument();
        fireEvent.click(closed);
        expect(
            screen.getByText('За столом «Пайка 1_2» працюють лише: Паяльщик.'),
        ).toBeInTheDocument();
    });

    it('narrows the list by code or name', async () => {
        renderTab();

        fireEvent.change(await screen.findByLabelText('Пошук столу'), {
            target: { value: 's1_1' },
        });

        expect(screen.getByRole('button', { name: 'Зайняти стіл Пайка 1_1' })).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Зайняти стіл Зварка 1_1' })).toBeNull();

        fireEvent.change(screen.getByLabelText('Пошук столу'), { target: { value: 'щось' } });
        expect(screen.getByText('Столу «щось» немає.')).toBeInTheDocument();
    });

    it('takes a table from its row', async () => {
        renderTab();

        fireEvent.click(await screen.findByRole('button', { name: 'Зайняти стіл Зварка 1_1' }));

        await waitFor(() => expect(productionApi.bind).toHaveBeenCalledWith('w1_1', undefined));
    });

    it('says the camera cannot open here instead of offering a button that does nothing', async () => {
        Reflect.deleteProperty(navigator, 'mediaDevices');
        renderTab();

        expect(await screen.findByText(CAMERA_UNAVAILABLE)).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Сканувати/ })).toBeNull();
        expect(screen.getByLabelText('Код столу')).toBeInTheDocument();
    });

    it('offers the camera by a tap, never on its own', async () => {
        const getUserMedia = vi.fn();
        Object.defineProperty(navigator, 'mediaDevices', {
            configurable: true,
            value: { getUserMedia },
        });
        renderTab();

        expect(
            await screen.findByRole('button', { name: 'Сканувати наклейку столу' }),
        ).toBeInTheDocument();
        expect(getUserMedia).not.toHaveBeenCalled();
    });

    it('offers no door to a phone not proved at a table today, only the way back', async () => {
        vi.mocked(authApi.getMyTables).mockRejectedValue(
            new ApiError(403, { detail: FLOOR_PROOF }),
        );
        renderTab();

        expect(await screen.findByRole('alert')).toHaveTextContent(FLOOR_PROOF);
        expect(screen.queryByLabelText('Код столу')).toBeNull();
        expect(screen.getByRole('button', { name: 'Спробувати ще раз' })).toBeInTheDocument();
    });

    it('opens its own login link with the id of a table screen code, never the scanned address', async () => {
        renderTab();

        fireEvent.change(await screen.findByLabelText('Код столу'), {
            target: { value: 'https://evil.example/?session=ab3_d-ef9hij' },
        });
        fireEvent.click(screen.getByRole('button', { name: 'Зайняти стіл' }));

        expect(await screen.findByText('login page')).toBeInTheDocument();
        expect(productionApi.bind).not.toHaveBeenCalled();
    });

    it('keeps the unit-label sentence for a pack pasted into the code field', async () => {
        renderTab();

        fireEvent.change(await screen.findByLabelText('Код столу'), {
            target: { value: '0000012345' },
        });
        fireEvent.click(screen.getByRole('button', { name: 'Зайняти стіл' }));

        expect(await screen.findByRole('alert')).toHaveTextContent(SCANNED_A_UNIT);
    });
});
