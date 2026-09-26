import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import {
    productionApi,
    type HallDocument,
    type HallItem,
    type WorkplaceWithBinding,
} from '@/api/production.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { useManagementSession } from '@/features/auth/hooks/useManagementSession';
import HallPlan from './HallPlan';
import { TABLE_NEEDS_A_ZONE } from './hallCodes';

vi.mock('@/api/production.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/production.api')>();
    return {
        ...actual,
        productionApi: {
            ...actual.productionApi,
            getHall: vi.fn(),
            saveHall: vi.fn(),
            seedHall: vi.fn(),
            getWorkplaces: vi.fn(),
            createWorkplace: vi.fn(),
            updateWorkplace: vi.fn(),
        },
    };
});
vi.mock('@/features/auth/hooks/useManagementSession', () => ({ useManagementSession: vi.fn() }));
vi.mock('@/hooks/useStationChannel', () => ({ useStationChannel: vi.fn(() => true) }));

const ZONE: HallItem = {
    id: 'zone-s',
    kind: 'zone',
    x: 0,
    y: 0,
    w: 400,
    h: 200,
    z: 0,
    payload: { label: 'Пайка', letter: 's' },
};
const PLACED: HallItem = {
    id: 'wp-s1_1',
    kind: 'workplace',
    x: 40,
    y: 40,
    w: 40,
    h: 40,
    z: 2,
    payload: { workplace_id: 1 },
};
const PLANNED: HallItem = {
    id: 'wp-s1_2',
    kind: 'workplace',
    x: 120,
    y: 40,
    w: 40,
    h: 40,
    z: 2,
    payload: { planned_code: 's1_2', label_uk: 'Пайка 1_2', station_kind: 'soldering' },
};

const table = (id: number, code: string, extra: Partial<WorkplaceWithBinding> = {}) =>
    ({
        id,
        code,
        station_kind: 'soldering',
        label_uk: `Пайка ${code.slice(1)}`,
        is_active: true,
        display_order: 9999,
        allowed_posts: null,
        binding: null,
        printer_id: null,
        printer_label: null,
        ...extra,
    }) satisfies WorkplaceWithBinding;

const OCCUPIED = table(1, 's1_1', {
    binding: {
        worker_id: 7,
        full_name: 'Ковальова Наталія Петрівна',
        unique_code: '007',
        post_label: 'Паяльник',
        photo_version: null,
        bound_at: '2026-09-26T05:10:00+00:00',
    },
});

const hall = (items: HallItem[], version = 3): HallDocument => ({
    key: 'hall',
    version,
    items,
    updated_by_name: 'Шпак Ж.',
    updated_at: '2026-09-26T08:00:00+00:00',
});

function signIn(permissions: string[]) {
    vi.mocked(useManagementSession).mockReturnValue({
        isLoading: false,
        isReady: true,
        permissions,
    } as unknown as ReturnType<typeof useManagementSession>);
}

function renderPlan() {
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <MemoryRouter>
            <QueryClientProvider client={client}>
                <ToastProvider>
                    <ConfirmProvider>{children}</ConfirmProvider>
                </ToastProvider>
            </QueryClientProvider>
        </MemoryRouter>
    );
    return render(<HallPlan />, { wrapper });
}

/** Press an item on the plan the way a mouse does. */
function press(container: HTMLElement, id: string) {
    const target = container.querySelector(`[data-hall-item="${id}"]`);
    if (!target) throw new Error(`no item ${id} on the plan`);
    fireEvent.pointerDown(target, { button: 0, clientX: 10, clientY: 10, pointerId: 1 });
    fireEvent.pointerUp(target, { button: 0, clientX: 10, clientY: 10, pointerId: 1 });
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(productionApi.getWorkplaces).mockResolvedValue([OCCUPIED, table(2, 's9_9')]);
});

describe('HallPlan for a reader of the floor', () => {
    beforeEach(() => signIn(['view_production']));

    it('draws the plan and says who works at a table, with no way to arrange it', async () => {
        vi.mocked(productionApi.getHall).mockResolvedValue(hall([ZONE, PLACED]));
        const { container } = renderPlan();

        await screen.findByText('Пайка · s');
        expect(screen.queryByRole('button', { name: 'Редагувати схему' })).toBeNull();
        expect(screen.getByText(/Збережено .* · Шпак Ж\. · версія 3/)).toBeTruthy();

        await waitFor(() =>
            expect(container.querySelector('[data-hall-item="wp-s1_1"]')).toBeTruthy(),
        );
        press(container, 'wp-s1_1');

        expect(await screen.findByText(/Ковальова Наталія Петрівна, з/)).toBeTruthy();
        expect(screen.queryByRole('button', { name: 'Вимкнути стіл' })).toBeNull();
    });

    it('says an empty plan is empty, and who fills it', async () => {
        vi.mocked(productionApi.getHall).mockResolvedValue(hall([], 1));
        renderPlan();

        expect(await screen.findByText('Схема залу ще порожня')).toBeTruthy();
        expect(screen.getByText(/Схему розставляє той, хто керує виробництвом/)).toBeTruthy();
        expect(screen.queryByRole('button', { name: 'Заповнити з книги залу' })).toBeNull();
    });
});

describe('HallPlan for whoever manages the floor', () => {
    beforeEach(() => signIn(['view_production', 'manage_production']));

    it('adds a zone in edit mode and saves the drawing over the version it came from', async () => {
        const user = userEvent.setup();
        vi.mocked(productionApi.getHall).mockResolvedValue(hall([ZONE, PLACED]));
        vi.mocked(productionApi.saveHall).mockImplementation((_version, items) =>
            Promise.resolve(hall(items, 4)),
        );
        renderPlan();

        await user.click(await screen.findByRole('button', { name: 'Редагувати схему' }));
        const save = screen.getByRole('button', { name: 'Зберегти схему' });
        expect((save as HTMLButtonElement).disabled).toBe(true);

        await user.click(screen.getByRole('button', { name: 'Ділянка' }));
        expect(screen.getByText('Не збережено: змін 1')).toBeTruthy();
        await user.click(screen.getByRole('button', { name: 'Зберегти схему' }));

        await waitFor(() => expect(productionApi.saveHall).toHaveBeenCalledTimes(1));
        const [version, items] = vi.mocked(productionApi.saveHall).mock.calls[0] ?? [];
        expect(version).toBe(3);
        expect(items?.map((item) => item.id)).toEqual(['zone-s', 'wp-s1_1', 'zone-1']);
        expect(await screen.findByText(/версія 4/)).toBeTruthy();
        expect(screen.getByRole('button', { name: 'Редагувати схему' })).toBeTruthy();
    });

    it('refuses to code a table outside every zone, and says why', async () => {
        const user = userEvent.setup();
        vi.mocked(productionApi.getHall).mockResolvedValue(hall([ZONE]));
        renderPlan();

        await user.click(await screen.findByRole('button', { name: 'Редагувати схему' }));
        // Nothing clicked yet: the point is the canvas centre, which the test
        // DOM measures as nothing at all -- outside the one zone.
        await user.click(screen.getByRole('button', { name: 'Стіл' }));

        expect(await screen.findByText(TABLE_NEEDS_A_ZONE)).toBeTruthy();
    });

    it('names who saved first when the save is over an older version', async () => {
        const user = userEvent.setup();
        vi.mocked(productionApi.getHall).mockResolvedValue(hall([ZONE]));
        const sentence =
            'Схему вже зберіг Бражник С. о 11:40 26.09 (версія 4). Ваші зміни не записано — ' +
            'завантажте нову версію й повторіть.';
        vi.mocked(productionApi.saveHall).mockRejectedValue(
            new ApiError(409, { detail: sentence, code: 'stale_version' }),
        );
        renderPlan();

        await user.click(await screen.findByRole('button', { name: 'Редагувати схему' }));
        await user.click(screen.getByRole('button', { name: 'Напис' }));
        await user.click(screen.getByRole('button', { name: 'Зберегти схему' }));

        expect(await screen.findByText(sentence)).toBeTruthy();
        expect(screen.getByRole('button', { name: 'Завантажити нову версію' })).toBeTruthy();
        // The drawing is not lost: the person is still arranging it.
        expect(screen.getByText('Не збережено: змін 1')).toBeTruthy();
    });

    it('creates a table on paper and points the plan at its new row', async () => {
        const user = userEvent.setup();
        vi.mocked(productionApi.getHall).mockResolvedValue(hall([ZONE, PLANNED]));
        vi.mocked(productionApi.createWorkplace).mockResolvedValue(
            table(40, 's1_2', { label_uk: 'Пайка 1_2' }),
        );
        vi.mocked(productionApi.saveHall).mockImplementation((_v, items) =>
            Promise.resolve(hall(items, 4)),
        );
        const { container } = renderPlan();

        await user.click(await screen.findByRole('button', { name: 'Редагувати схему' }));
        press(container, 'wp-s1_2');
        await user.click(await screen.findByRole('button', { name: 'Створити стіл' }));

        await waitFor(() =>
            expect(productionApi.createWorkplace).toHaveBeenCalledWith({
                code: 's1_2',
                station_kind: 'soldering',
                label_uk: 'Пайка 1_2',
            }),
        );
        await user.click(screen.getByRole('button', { name: 'Зберегти схему' }));
        await waitFor(() => expect(productionApi.saveHall).toHaveBeenCalled());
        const items = vi.mocked(productionApi.saveHall).mock.calls[0]?.[1];
        expect(items?.find((item) => item.id === 'wp-s1_2')?.payload).toEqual({ workplace_id: 40 });
    });

    it('lists the tables that stand nowhere on the plan, and places one', async () => {
        const user = userEvent.setup();
        vi.mocked(productionApi.getHall).mockResolvedValue(hall([ZONE, PLACED]));
        renderPlan();

        await user.click(await screen.findByRole('button', { name: 'Редагувати схему' }));
        expect(await screen.findByText('Столи поза схемою: 1')).toBeTruthy();
        await user.click(screen.getByRole('button', { name: 'Поставити' }));

        expect(screen.queryByText('Столи поза схемою: 1')).toBeNull();
        expect(screen.getByText('Не збережено: змін 1')).toBeTruthy();
    });

    it('fills an empty plan from the workbook only after saying what it will create', async () => {
        const user = userEvent.setup();
        vi.mocked(productionApi.getHall).mockResolvedValue(hall([], 1));
        vi.mocked(productionApi.seedHall).mockResolvedValue({
            ...hall([ZONE, PLACED], 2),
            seeded: { created: 56, linked: 0, tables: 56, planned: 36 },
        });
        renderPlan();

        await user.click(await screen.findByRole('button', { name: 'Заповнити з книги залу' }));
        expect(await screen.findByText(/56 столів пайки й зварки/)).toBeTruthy();
        expect(productionApi.seedHall).not.toHaveBeenCalled();
        await user.click(screen.getByRole('button', { name: 'Заповнити схему' }));

        await waitFor(() => expect(productionApi.seedHall).toHaveBeenCalledTimes(1));
        expect(await screen.findByText('Пайка · s')).toBeTruthy();
    });

    it('switches a table off from the plan at once, without a save', async () => {
        const user = userEvent.setup();
        vi.mocked(productionApi.getHall).mockResolvedValue(hall([ZONE, PLACED]));
        vi.mocked(productionApi.updateWorkplace).mockResolvedValue({
            ...table(1, 's1_1'),
            is_active: false,
        });
        const { container } = renderPlan();

        await screen.findByText('Пайка · s');
        await waitFor(() =>
            expect(container.querySelector('[data-hall-item="wp-s1_1"]')).toBeTruthy(),
        );
        press(container, 'wp-s1_1');
        await user.click(await screen.findByRole('button', { name: 'Вимкнути стіл' }));

        await waitFor(() =>
            expect(productionApi.updateWorkplace).toHaveBeenCalledWith(1, { is_active: false }),
        );
        expect(productionApi.saveHall).not.toHaveBeenCalled();
    });
});
