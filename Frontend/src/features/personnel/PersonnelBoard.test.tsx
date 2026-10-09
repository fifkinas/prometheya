import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { ReactNode } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { StaffMember } from '@/api/admin.api';
import { ApiError } from '@/api/client';
import {
    personnelApi,
    type PersonnelBoard as Board,
    type PersonnelItem,
} from '@/api/personnel.api';
import { useManagementSession } from '@/features/auth/hooks/useManagementSession';
import { useStaffQuery } from '@/features/staff/api/staffQueries';
import { AUTOSAVE_DEBOUNCE_MS } from './boardAutosave';
import PersonnelBoard, { BOARD_REFUSAL } from './PersonnelBoard';

vi.mock('@/api/personnel.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/personnel.api')>();
    return { ...actual, personnelApi: { getBoard: vi.fn(), saveBoard: vi.fn() } };
});
vi.mock('@/features/auth/hooks/useManagementSession', () => ({ useManagementSession: vi.fn() }));
vi.mock('@/features/staff/api/staffQueries', () => ({ useStaffQuery: vi.fn() }));
vi.mock('@/features/staff/useSpecLabels', () => ({
    useSpecLabels: () => (code: string | null | undefined) =>
        ({ solderer: 'Паяльник', welder: 'Зварник' })[code ?? ''] ?? 'Без посади',
}));

const person = (id: number, name: string, over: Partial<StaffMember> = {}): StaffMember => ({
    id,
    unique_code: String(100 + id),
    full_name: name,
    specialization: 'solderer',
    system_role: 'worker',
    is_hidden: false,
    today_total: 0,
    today_output: 0,
    spec_order: 1,
    ...over,
});

const ROSTER = [
    person(1, 'Бондар Ірина Петрівна'),
    person(2, 'Шевчук Олег', { specialization: 'welder', spec_order: 2 }),
    person(3, 'Партнер Із Дніпра', { is_external: true }),
    person(4, 'Прихована Людина', { is_hidden: true }),
];

const card = (workerId: number, over: Partial<PersonnelItem> = {}): PersonnelItem => ({
    id: `person-${workerId}`,
    kind: 'person',
    x: 0,
    y: 0,
    w: 160,
    h: 80,
    z: 1,
    payload: { worker_id: workerId, name_copy: 'Копія Імені', post_copy: 'Копія посади' },
    ...over,
});

const board = (items: PersonnelItem[], version = 0): Board => ({
    key: 'personnel',
    version,
    items,
    updated_by_name: version ? 'Шпак Ж.' : null,
    updated_at: version ? '2026-10-09T05:00:00+00:00' : null,
});

function signIn(rank: number) {
    vi.mocked(useManagementSession).mockReturnValue({
        isLoading: false,
        isReady: true,
        rank,
        role: rank >= 6 ? 'super_admin' : 'shift_lead',
        permissions: ['access_control_panel'],
    } as unknown as ReturnType<typeof useManagementSession>);
}

function renderBoard() {
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <MemoryRouter>
            <QueryClientProvider client={client}>{children}</QueryClientProvider>
        </MemoryRouter>
    );
    return render(<PersonnelBoard />, { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(useStaffQuery).mockReturnValue({
        data: ROSTER,
        isLoading: false,
        isError: false,
        isSuccess: true,
        error: null,
    } as unknown as ReturnType<typeof useStaffQuery>);
});

afterEach(() => {
    vi.useRealTimers();
});

describe('PersonnelBoard and its door', () => {
    it('refuses below the shift lead with the server’s own sentence and asks nothing', () => {
        signIn(4);
        renderBoard();

        expect(screen.getByRole('alert')).toHaveTextContent(BOARD_REFUSAL);
        expect(personnelApi.getBoard).not.toHaveBeenCalled();
    });

    it('opens for the shift lead on an empty board with the first step said', async () => {
        signIn(5);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(board([]));
        renderBoard();

        expect(
            await screen.findByText('На дошці ще нікого. «Додати людину» — перша картка.'),
        ).toBeInTheDocument();
        expect(
            screen.getByRole('application', { name: /Дошка розподілу персоналу/ }),
        ).toBeInTheDocument();
        expect(screen.getByText('Зберігається сама після кожної зміни')).toBeInTheDocument();
    });
});

describe('PersonnelBoard «Додати людину»', () => {
    it('offers the plant’s people by post, without a partner or a hidden person, the placed muted', async () => {
        signIn(6);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(board([card(2)], 3));
        renderBoard();

        fireEvent.click(await screen.findByRole('button', { name: /Додати людину/ }));
        const picker = screen.getByRole('region', { name: 'Додати людину' });

        expect(within(picker).getByText('Паяльник')).toBeInTheDocument();
        expect(within(picker).getByText('Зварник')).toBeInTheDocument();
        expect(within(picker).queryByText(/Партнер/)).not.toBeInTheDocument();
        expect(within(picker).queryByText(/Прихована/)).not.toBeInTheDocument();
        const placed = within(picker).getByRole('button', { name: /Шевчук О\./ });
        expect(placed).toBeDisabled();
        expect(placed).toHaveTextContent('вже на дошці');
    });

    it('places a card with one tap and saves the board by itself, once, a moment later', async () => {
        vi.useFakeTimers({ shouldAdvanceTime: true });
        signIn(6);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(board([]));
        vi.mocked(personnelApi.saveBoard).mockImplementation((version, items) =>
            Promise.resolve({ ...board(items, version + 1) }),
        );
        const { container } = renderBoard();

        fireEvent.click(await screen.findByRole('button', { name: /Додати людину/ }));
        fireEvent.click(screen.getByRole('button', { name: /Бондар І\. П\./ }));

        expect(container.querySelector('[data-hall-item="person-1"]')).not.toBeNull();
        expect(screen.getByText('Зберігаємо…')).toBeInTheDocument();
        expect(personnelApi.saveBoard).not.toHaveBeenCalled();

        await act(async () => {
            await vi.advanceTimersByTimeAsync(AUTOSAVE_DEBOUNCE_MS);
        });

        expect(personnelApi.saveBoard).toHaveBeenCalledTimes(1);
        const [version, items] = vi.mocked(personnelApi.saveBoard).mock.calls[0] ?? [];
        expect(version).toBe(0);
        expect(items).toEqual([
            expect.objectContaining({ kind: 'person', payload: { worker_id: 1 } }),
        ]);
        await waitFor(() =>
            expect(screen.getByText(/Збережено 09\.10 о 08:00/)).toBeInTheDocument(),
        );
    });
});

describe('PersonnelBoard and a newer board', () => {
    it('stops at a save over somebody else’s and offers to load theirs', async () => {
        vi.useFakeTimers({ shouldAdvanceTime: true });
        signIn(6);
        const sentence = 'Хтось зберіг новішу версію: Шпак Ж. о 08:05. Завантажте її.';
        vi.mocked(personnelApi.getBoard).mockResolvedValue(board([card(1)], 3));
        vi.mocked(personnelApi.saveBoard).mockRejectedValue(
            new ApiError(409, { detail: sentence, code: 'stale_version' }),
        );
        renderBoard();

        fireEvent.click(await screen.findByRole('button', { name: 'Текст' }));
        await act(async () => {
            await vi.advanceTimersByTimeAsync(AUTOSAVE_DEBOUNCE_MS);
        });

        const banner = await screen.findByRole('alert');
        expect(banner).toHaveTextContent(sentence);
        expect(
            within(banner).getByRole('button', { name: 'Завантажити нову версію' }),
        ).toBeInTheDocument();
        // Nothing more is drawn onto a board that cannot be saved.
        expect(screen.getByRole('button', { name: 'Таблиця' })).toBeDisabled();
    });
});

describe('PersonnelBoard and a person card', () => {
    it('opens the card in the control panel from the inspector', async () => {
        signIn(6);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(board([card(1)], 3));
        const { container } = renderBoard();

        await waitFor(() =>
            expect(container.querySelector('[data-hall-item="person-1"]')).not.toBeNull(),
        );
        const target = container.querySelector('[data-hall-item="person-1"]');
        if (!target) throw new Error('no card');
        fireEvent.pointerDown(target, { button: 0, clientX: 10, clientY: 10, pointerId: 1 });
        fireEvent.pointerUp(target, { button: 0, clientX: 10, clientY: 10, pointerId: 1 });

        const link = screen.getByRole('link', { name: 'Відкрити картку' });
        expect(link).toHaveAttribute('href', '/control-panel?worker=1');
        // The roster's name, not the stored copy.
        expect(screen.getByText('Бондар Ірина Петрівна')).toBeInTheDocument();
    });

    it('draws a card whose worker left the roster muted, with the reason', async () => {
        signIn(6);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(board([card(99)], 3));
        renderBoard();

        expect(await screen.findByText('немає в списку працівників')).toBeInTheDocument();
        expect(screen.getByText('Копія І.')).toBeInTheDocument();
    });
});
