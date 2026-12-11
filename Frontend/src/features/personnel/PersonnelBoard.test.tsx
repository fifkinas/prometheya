import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { ReactNode } from 'react';
import { MemoryRouter } from 'react-router-dom';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { StaffMember } from '@/api/admin.api';
import { ApiError } from '@/api/client';
import { directorApi, type LiveAttendanceRow } from '@/api/director.api';
import {
    personnelApi,
    type PersonnelBoard as Board,
    type PersonnelItem,
} from '@/api/personnel.api';
import { productionApi, type HallItem } from '@/api/production.api';
import { personnelKeys } from '@/api/queryKeys';
import { useManagementSession } from '@/features/auth/hooks/useManagementSession';
import { useStaffQuery } from '@/features/staff/api/staffQueries';
import { daysBeforeISO, todayKyivISO } from '@/lib/date';
import { AUTOSAVE_DEBOUNCE_MS } from './boardAutosave';
import PersonnelBoard, { BOARD_REFUSAL, ROUTE_REFUSAL, SCHEME_LOCKED } from './PersonnelBoard';
import { printDayWords, slotFor } from './personnelCodes';
import { DRAFT_DROPPED, keepScheme } from './schemeCodes';

vi.mock('@/api/personnel.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/personnel.api')>();
    return {
        ...actual,
        personnelApi: {
            getBoard: vi.fn(),
            saveBoard: vi.fn(),
            getDays: vi.fn(),
            getTables: vi.fn(),
            exportUrl: actual.personnelApi.exportUrl,
        },
    };
});
vi.mock('@/api/production.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/production.api')>();
    return {
        ...actual,
        productionApi: {
            ...actual.productionApi,
            saveHall: vi.fn(),
            seedHall: vi.fn(),
            createWorkplace: vi.fn(),
            updateWorkplace: vi.fn(),
            getWorkplaces: vi.fn(),
            getTableDevices: vi.fn(),
            getPostOptions: vi.fn(),
        },
    };
});
vi.mock('@/api/director.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/director.api')>();
    return { ...actual, directorApi: { getLiveAttendance: vi.fn() } };
});
vi.mock('@/features/auth/hooks/useManagementSession', () => ({ useManagementSession: vi.fn() }));
vi.mock('@/features/staff/api/staffQueries', () => ({ useStaffQuery: vi.fn() }));
vi.mock('@/features/staff/useSpecLabels', () => ({
    useSpecLabels: () => (code: string | null | undefined) =>
        ({ solderer: 'Паяльщик', welder: 'Зварник' })[code ?? ''] ?? 'Без посади',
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

function signIn(rank: number, permissions = ['access_control_panel', 'view_all_logs']) {
    vi.mocked(useManagementSession).mockReturnValue({
        isLoading: false,
        isReady: true,
        rank,
        role: rank >= 6 ? 'super_admin' : 'shift_lead',
        permissions,
    } as unknown as ReturnType<typeof useManagementSession>);
}

const marked = (
    workerId: number,
    over: Partial<LiveAttendanceRow['marks'][number]> = {},
): LiveAttendanceRow => ({
    worker_id: workerId,
    worker_name: 'Будь-хто',
    specialization: 'solderer',
    has_conflict: false,
    marks: [
        {
            att_id: workerId,
            foreman: 'Шпак Ж.',
            is_present: true,
            hours: 9,
            minutes: 0,
            live_hours: 2,
            live_minutes: 15,
            ...over,
        },
    ],
});

function renderBoard(props: { embedded?: boolean; onOpenCard?: (workerId: number) => void } = {}) {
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
    return { ...render(<PersonnelBoard {...props} />, { wrapper }), client };
}

beforeEach(() => {
    vi.clearAllMocks();
    // «Я» review D4: the scheme draft outlives a board; no test inherits one.
    keepScheme(null);
    vi.mocked(useStaffQuery).mockReturnValue({
        data: ROSTER,
        isLoading: false,
        isError: false,
        isSuccess: true,
        error: null,
    } as unknown as ReturnType<typeof useStaffQuery>);
    vi.mocked(directorApi.getLiveAttendance).mockResolvedValue([]);
    vi.mocked(personnelApi.getDays).mockResolvedValue([]);
    vi.mocked(personnelApi.getTables).mockResolvedValue({ tables: [], posts: [] });
    // «Я-20»: a table's card reads the table itself; table 7 is the one the
    // board's tests draw.
    vi.mocked(productionApi.getWorkplaces).mockResolvedValue([
        {
            id: 7,
            code: 's1_1',
            label_uk: 'Пайка 1_1',
            station_kind: 'soldering',
            is_active: true,
            first_on_at: null,
            can_delete: false,
            allowed_posts: null,
            binding: null,
            printer_id: null,
            printer_label: null,
        },
    ]);
    vi.mocked(productionApi.getTableDevices).mockResolvedValue({ zones: [], tables: [] });
    vi.mocked(productionApi.getPostOptions).mockResolvedValue([]);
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

    it('names what it needs when the route sends somebody away', () => {
        signIn(4);
        renderBoard();

        expect(useManagementSession).toHaveBeenCalledWith('access_control_panel', ROUTE_REFUSAL);
        expect(ROUTE_REFUSAL).toBe(
            'Розподіл персоналу відкривається з посади керівника зміни і вище',
        );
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

/**
 * «Розподіл» in the control panel («И-6e»): the panel's chrome stands around
 * the board, so the page's own top bar and its way back are not drawn — and
 * the save line moves into the tools.
 */
describe('PersonnelBoard inside the control panel', () => {
    it('draws no back link and no page heading, and still says what is saved', async () => {
        signIn(5);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(board([]));
        renderBoard({ embedded: true });

        expect(
            await screen.findByRole('application', { name: /Дошка розподілу персоналу/ }),
        ).toBeInTheDocument();
        expect(screen.queryByRole('link', { name: 'Панель керування' })).not.toBeInTheDocument();
        expect(
            screen.queryByRole('heading', { name: 'Розподіл персоналу' }),
        ).not.toBeInTheDocument();
        expect(screen.getByText('Зберігається сама після кожної зміни')).toBeInTheDocument();
    });

    // At 375 inside the panel the frame has a minimum height only: a canvas
    // sized by percentage fell back to the SVG's 150px.
    it('pins the canvas to the four sides of its frame', async () => {
        signIn(5);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(board([]));
        renderBoard({ embedded: true });

        const canvas = await screen.findByRole('application', {
            name: /Дошка розподілу персоналу/,
        });
        const box = screen.getByTestId('board-canvas-box');
        expect(box).toHaveClass('absolute', 'inset-0');
        expect(box).toContainElement(canvas);
    });

    // «И-6i»: the frame fills the panel by layout; a guessed
    // `calc(100dvh - Nrem)` left the section taller than the room and the
    // page scrolled under the plan.
    it('sizes its frame by the layout, not by a guessed offset', async () => {
        signIn(5);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(board([]));
        renderBoard({ embedded: true });

        await screen.findByRole('application', { name: /Дошка розподілу персоналу/ });
        const frame = screen.getByTestId('board-frame');
        expect(frame.className).not.toContain('calc(100dvh');
        expect(frame).toHaveClass('lg:flex-1');
    });

    it('draws both on its own page', async () => {
        signIn(5);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(board([]));
        renderBoard();

        await screen.findByRole('application', { name: /Дошка розподілу персоналу/ });
        expect(screen.getByRole('link', { name: 'Панель керування' })).toHaveAttribute(
            'href',
            '/control-panel',
        );
        expect(screen.getByRole('heading', { name: 'Розподіл персоналу' })).toBeInTheDocument();
    });

    it('hands «Відкрити картку» to the panel instead of a link', async () => {
        signIn(6);
        const onOpenCard = vi.fn();
        vi.mocked(personnelApi.getBoard).mockResolvedValue(board([card(1)], 3));
        const { container } = renderBoard({ embedded: true, onOpenCard });

        await waitFor(() =>
            expect(container.querySelector('[data-hall-item="person-1"]')).not.toBeNull(),
        );
        const target = container.querySelector('[data-hall-item="person-1"]');
        if (!target) throw new Error('no card');
        fireEvent.pointerDown(target, { button: 0, clientX: 10, clientY: 10, pointerId: 1 });
        fireEvent.pointerUp(target, { button: 0, clientX: 10, clientY: 10, pointerId: 1 });

        expect(screen.queryByRole('link', { name: 'Відкрити картку' })).not.toBeInTheDocument();
        fireEvent.click(screen.getByRole('button', { name: 'Відкрити картку' }));
        expect(onOpenCard).toHaveBeenCalledWith(1);
    });
});

describe('PersonnelBoard «Додати людину»', () => {
    it('offers the plant’s people by post, without a partner or a hidden person, the placed muted', async () => {
        signIn(6);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(board([card(2)], 3));
        renderBoard();

        fireEvent.click(await screen.findByRole('button', { name: /Додати людину/ }));
        const picker = screen.getByRole('region', { name: 'Додати людину' });

        expect(within(picker).getByText('Паяльщик')).toBeInTheDocument();
        expect(within(picker).getByText('Зварник')).toBeInTheDocument();
        expect(within(picker).queryByText(/Партнер/)).not.toBeInTheDocument();
        expect(within(picker).queryByText(/Прихована/)).not.toBeInTheDocument();
        const placed = within(picker).getByRole('button', { name: /Шевчук О\./ });
        expect(placed).toBeDisabled();
        expect(placed).toHaveTextContent('вже на дошці');
    });

    it('keeps the people a failed refetch of the roster could not replace, and says so', async () => {
        signIn(6);
        const refetch = vi.fn();
        vi.mocked(useStaffQuery).mockReturnValue({
            data: ROSTER,
            isLoading: false,
            isError: true,
            isSuccess: false,
            isFetching: false,
            error: new ApiError(502, null),
            refetch,
        } as unknown as ReturnType<typeof useStaffQuery>);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(board([], 3));
        renderBoard();

        fireEvent.click(await screen.findByRole('button', { name: /Додати людину/ }));
        const picker = screen.getByRole('region', { name: 'Додати людину' });

        expect(within(picker).getByRole('alert')).toHaveTextContent(
            'Список людей не оновився, показано останній',
        );
        expect(within(picker).getByRole('button', { name: /Бондар І\./ })).toBeEnabled();

        fireEvent.click(within(picker).getByRole('button', { name: 'Завантажити ще раз' }));
        expect(refetch).toHaveBeenCalledTimes(1);
    });

    it('says a roster that could not be read at all, with the way to try again', async () => {
        signIn(6);
        vi.mocked(useStaffQuery).mockReturnValue({
            data: undefined,
            isLoading: false,
            isError: true,
            isSuccess: false,
            isFetching: false,
            error: new ApiError(502, null),
            refetch: vi.fn(),
        } as unknown as ReturnType<typeof useStaffQuery>);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(board([], 3));
        renderBoard();

        fireEvent.click(await screen.findByRole('button', { name: /Додати людину/ }));
        const picker = screen.getByRole('region', { name: 'Додати людину' });

        expect(within(picker).getByRole('alert')).toHaveTextContent('Список людей не завантажився');
        expect(within(picker).getByRole('button', { name: 'Завантажити ще раз' })).toBeEnabled();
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

describe('PersonnelBoard frames', () => {
    it('draws «Рамка» empty, and a person picked next lands in it and is counted', async () => {
        signIn(6);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(board([]));
        const { container } = renderBoard();

        fireEvent.click(await screen.findByRole('button', { name: 'Рамка' }));

        expect(container.querySelector('[data-hall-item="frame-1"]')).not.toBeNull();
        expect(screen.getByText('Порожня')).toBeInTheDocument();
        expect(screen.getByLabelText('Назва рамки')).toHaveValue('Нова рамка');

        fireEvent.click(screen.getByRole('button', { name: /Додати людину/ }));
        fireEvent.click(screen.getByRole('button', { name: /Бондар І\. П\./ }));

        expect(screen.getByText('У рамці: 1')).toBeInTheDocument();
    });

    it('counts the cards already standing in a frame', async () => {
        signIn(6);
        const frame: PersonnelItem = {
            id: 'frame-1',
            kind: 'frame',
            x: 0,
            y: 0,
            w: 480,
            h: 320,
            z: -1,
            payload: { label: 'Пайка' },
        };
        vi.mocked(personnelApi.getBoard).mockResolvedValue(
            board([frame, card(1, { x: 40, y: 40 }), card(2, { id: 'person-2', x: 900 })], 3),
        );
        renderBoard();

        expect(await screen.findByText('У рамці: 1')).toBeInTheDocument();
        expect(screen.getByText('Пайка')).toBeInTheDocument();
    });
});

describe('PersonnelBoard and today’s marks', () => {
    it('says on each card who is here, who is away and why, and who is not marked', async () => {
        signIn(5);
        vi.mocked(directorApi.getLiveAttendance).mockResolvedValue([
            marked(1),
            marked(2, {
                is_present: false,
                absence_reason: 'sick',
                live_hours: 0,
                live_minutes: 0,
            }),
        ]);
        const third = person(5, 'Коваль Петро');
        vi.mocked(useStaffQuery).mockReturnValue({
            data: [...ROSTER, third],
            isLoading: false,
            isError: false,
            isSuccess: true,
            error: null,
        } as unknown as ReturnType<typeof useStaffQuery>);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(
            board(
                [card(1), card(2, { id: 'person-2', x: 200 }), card(5, { id: 'person-5', x: 400 })],
                3,
            ),
        );
        renderBoard();

        expect(await screen.findByText('На зміні · 2г 15хв')).toBeInTheDocument();
        expect(screen.getByText('Лікарняний')).toBeInTheDocument();
        expect(screen.getByText('Без відмітки')).toBeInTheDocument();
        expect(directorApi.getLiveAttendance).toHaveBeenCalledWith(todayKyivISO(), false);
    });

    it('leaves the marks out, and asks nothing, without the roster’s right', async () => {
        signIn(5, ['access_control_panel']);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(board([card(1)], 3));
        const { container } = renderBoard();

        await waitFor(() =>
            expect(container.querySelector('[data-hall-item="person-1"]')).not.toBeNull(),
        );
        expect(directorApi.getLiveAttendance).not.toHaveBeenCalled();
        expect(screen.queryByText('Без відмітки')).not.toBeInTheDocument();
    });

    it('says when today’s marks could not be read', async () => {
        signIn(6);
        vi.mocked(directorApi.getLiveAttendance).mockRejectedValue(
            new ApiError(503, { detail: 'База даних недоступна.' }),
        );
        vi.mocked(personnelApi.getBoard).mockResolvedValue(board([card(1)], 3));
        renderBoard();

        expect(await screen.findByText(/Явку на сьогодні не прочитано/)).toBeInTheDocument();
    });

    it('keeps the marks on the cards through a failed poll, and says they are the last read', async () => {
        signIn(5);
        vi.mocked(directorApi.getLiveAttendance).mockResolvedValue([marked(1)]);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(board([card(1)], 3));
        const { client } = renderBoard();
        expect(await screen.findByText('На зміні · 2г 15хв')).toBeInTheDocument();

        vi.mocked(directorApi.getLiveAttendance).mockRejectedValue(
            new ApiError(503, { detail: 'База даних недоступна.' }),
        );
        await client.refetchQueries({
            queryKey: personnelKeys.attendance(todayKyivISO(), false),
        });

        expect(await screen.findByText(/Явку не оновлено, показано останню/)).toBeInTheDocument();
        expect(screen.getByText('На зміні · 2г 15хв')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Завантажити ще раз' })).toBeInTheDocument();
    });

    it('keeps the board itself through a failed poll, and says it is the last read', async () => {
        signIn(5);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(board([card(1)], 3));
        const { client, container } = renderBoard();
        await waitFor(() =>
            expect(container.querySelector('[data-hall-item="person-1"]')).not.toBeNull(),
        );
        expect(screen.queryByText(/План не оновився/)).toBeNull();

        vi.mocked(personnelApi.getBoard).mockRejectedValue(new ApiError(502, null));
        await client.refetchQueries({ queryKey: personnelKeys.all });

        expect(await screen.findByText(/План не оновився, показано останній/)).toBeInTheDocument();
        expect(container.querySelector('[data-hall-item="person-1"]')).not.toBeNull();

        vi.mocked(personnelApi.getBoard).mockResolvedValue(board([card(1)], 3));
        fireEvent.click(screen.getByRole('button', { name: 'Завантажити ще раз' }));

        await waitFor(() => expect(screen.queryByText(/План не оновився/)).toBeNull());
        expect(container.querySelector('[data-hall-item="person-1"]')).not.toBeNull();
    });
});

/**
 * «И-6d»: the board has days and table cards. Opens on today; a day with no
 * plan of its own is the default offered as its draft; the reset and
 * «Зберегти як типовий» go through a confirm; a table card states its rule in a chip; the
 * picker counts who has a table.
 */
describe('PersonnelBoard and its days', () => {
    const TABLE = {
        id: 7,
        code: 's1_1',
        label_uk: 'Пайка 1_1',
        station_kind: 'soldering',
        is_active: true,
        hall: { x: 40, y: 80, w: 40, h: 40 },
    };
    const desk = (over: Partial<PersonnelItem['payload']> = {}): PersonnelItem => ({
        id: 'workplace-1',
        kind: 'workplace',
        x: 400,
        y: 0,
        w: 200,
        h: 200,
        z: 0,
        payload: { workplace_id: 7, people: [], posts: [], note: null, ...over },
    });
    const dayBoard = (items: PersonnelItem[], version: number, fromDefault = false): Board => ({
        ...board(items, version),
        key: `personnel_${todayKyivISO().replaceAll('-', '_')}`,
        ...(fromDefault && { from_default: true }),
    });

    it('opens on today, names the days, and marks a day with a plan of its own', async () => {
        signIn(5);
        const tomorrow = daysBeforeISO(todayKyivISO(), -1);
        vi.mocked(personnelApi.getDays).mockResolvedValue([tomorrow]);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(board([]));
        renderBoard();

        const strip = await screen.findByRole('navigation', { name: 'День плану' });
        expect(within(strip).getByRole('button', { name: 'Сьогодні' })).toHaveAttribute(
            'aria-pressed',
            'true',
        );
        expect(personnelApi.getBoard).toHaveBeenCalledWith(todayKyivISO());
        expect(
            await within(strip).findByRole('button', { name: 'Завтра, має свій план' }),
        ).toBeInTheDocument();

        fireEvent.click(within(strip).getByRole('button', { name: 'Типовий план' }));
        await waitFor(() => expect(personnelApi.getBoard).toHaveBeenCalledWith(null));
    });

    it('shows the default on a day that has no plan of its own, and says so', async () => {
        signIn(5);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(dayBoard([card(1)], 0, true));
        const { container } = renderBoard();

        await waitFor(() =>
            expect(container.querySelector('[data-hall-item="person-1"]')).not.toBeNull(),
        );
        expect(
            screen.getByText('Цей день іде за типовим планом — перша зміна збереже його окремо'),
        ).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Скинути день до типового' })).toBeDisabled();
    });

    it('resets the day to the default only after the confirm', async () => {
        vi.useFakeTimers({ shouldAdvanceTime: true });
        signIn(5);
        const fallback = board([card(2)], 4);
        vi.mocked(personnelApi.getBoard).mockImplementation((day) =>
            Promise.resolve(day === null ? fallback : dayBoard([card(1)], 2)),
        );
        vi.mocked(personnelApi.saveBoard).mockImplementation((version, items) =>
            Promise.resolve(dayBoard(items, version + 1)),
        );
        renderBoard();

        fireEvent.click(await screen.findByRole('button', { name: 'Скинути день до типового' }));
        const dialog = await screen.findByRole('dialog');
        expect(dialog).toHaveTextContent('дошка не зберігає попередніх версій');
        expect(personnelApi.saveBoard).not.toHaveBeenCalled();
        fireEvent.click(within(dialog).getByRole('button', { name: 'Скинути день' }));

        await screen.findByText(/тепер такий, як типовий/);
        await act(async () => {
            await vi.advanceTimersByTimeAsync(AUTOSAVE_DEBOUNCE_MS);
        });
        const [version, items, day] = vi.mocked(personnelApi.saveBoard).mock.calls[0] ?? [];
        expect([version, day]).toEqual([2, todayKyivISO()]);
        expect(items).toEqual(fallback.items);
    });

    it('saves the day as the default behind a confirm', async () => {
        signIn(5);
        vi.mocked(personnelApi.getBoard).mockImplementation((day) =>
            Promise.resolve(day === null ? board([], 6) : dayBoard([card(1)], 2)),
        );
        vi.mocked(personnelApi.saveBoard).mockImplementation((version, items) =>
            Promise.resolve(board(items, version + 1)),
        );
        renderBoard();

        fireEvent.click(await screen.findByRole('button', { name: 'Зберегти як типовий' }));
        const dialog = await screen.findByRole('dialog');
        fireEvent.click(within(dialog).getByRole('button', { name: 'Зберегти як типовий' }));

        await screen.findByText(/Типовий план тепер такий, як план на/);
        expect(personnelApi.saveBoard).toHaveBeenCalledWith(6, [card(1)], null);
    });

    it('draws a table card with its name, its code and its rule', async () => {
        signIn(5);
        vi.mocked(personnelApi.getTables).mockResolvedValue({ tables: [TABLE], posts: [] });
        vi.mocked(personnelApi.getBoard).mockResolvedValue(board([desk({ people: [1] })], 2));
        renderBoard();

        await waitFor(() => expect(screen.getByText('Пайка 1_1')).toBeInTheDocument());
        expect(screen.getByText('s1_1')).toBeInTheDocument();
        expect(screen.getByText('Закріплено: Бондар І. П.')).toBeInTheDocument();
    });

    it('counts who has a table in the picker and greys the placed', async () => {
        signIn(5);
        vi.mocked(personnelApi.getTables).mockResolvedValue({ tables: [TABLE], posts: [] });
        vi.mocked(personnelApi.getBoard).mockResolvedValue(board([desk({ people: [2] })], 2));
        renderBoard();

        fireEvent.click(await screen.findByRole('button', { name: /Додати людину/ }));
        const picker = screen.getByRole('region', { name: 'Додати людину' });

        expect(within(picker).getByText('Розставлено 1 з 2; без столу: 1')).toBeInTheDocument();
        await waitFor(() =>
            expect(within(picker).getByRole('button', { name: /Шевчук О\./ })).toHaveTextContent(
                'за столом «Пайка 1_1»',
            ),
        );
    });

    // «И-6f»: the plan on paper and as the managers' workbook.
    it('prints from the toolbar, and the sheet carries the day, the counts and the legend', async () => {
        signIn(5);
        const print = vi.spyOn(window, 'print').mockImplementation(() => undefined);
        vi.mocked(personnelApi.getTables).mockResolvedValue({ tables: [TABLE], posts: [] });
        vi.mocked(personnelApi.getBoard).mockResolvedValue(dayBoard([desk({ people: [2] })], 2));
        renderBoard();

        fireEvent.click(await screen.findByRole('button', { name: /Друкувати/ }));
        expect(print).not.toHaveBeenCalled();
        fireEvent.click(screen.getByRole('menuitem', { name: 'Вся схема' }));
        expect(print).toHaveBeenCalledTimes(1);

        act(() => {
            window.dispatchEvent(new Event('beforeprint'));
        });
        const sheet = document.body.querySelector('.personnel-print');
        expect(sheet).not.toBeNull();
        // «Я-6»: «Четвер, 16.10.2026», the counts, the scale, the legend.
        expect(sheet).toHaveTextContent(`Розподіл персоналу — ${printDayWords(todayKyivISO())}`);
        expect(sheet).toHaveTextContent(/^Розподіл персоналу — \S+, \d{2}\.\d{2}\.\d{4}/);
        expect(sheet).toHaveTextContent('Розставлено 1 з 2; без столу: 1');
        expect(sheet).toHaveTextContent('1 клітинка = 0,5 м');
        expect(sheet).toHaveTextContent('Стіл вимкнено');
        expect(sheet).toHaveTextContent('Заготовка — ще немає в книзі залу');
        expect(document.body.querySelectorAll('[data-testid="print-page"]')).toHaveLength(1);

        act(() => {
            window.dispatchEvent(new Event('afterprint'));
        });
        expect(document.body.querySelector('.personnel-print')).toBeNull();
        print.mockRestore();
    });

    it('opens the day’s workbook in a new tab', async () => {
        signIn(5);
        const open = vi.spyOn(window, 'open').mockImplementation(() => null);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(dayBoard([], 0, true));
        renderBoard();

        fireEvent.click(await screen.findByRole('button', { name: /Завантажити Excel/ }));

        expect(open).toHaveBeenCalledWith(
            `/api/v1/personnel/board/export.xlsx?day=${todayKyivISO()}`,
            '_blank',
            'noopener',
        );
        open.mockRestore();
    });

    // The browser look of 16.10.2026 at «И-6d».
    it('draws the own-plan dot in the button’s ink on the pressed day, and names it whole', async () => {
        signIn(5);
        const tomorrow = daysBeforeISO(todayKyivISO(), -1);
        vi.mocked(personnelApi.getDays).mockResolvedValue([todayKyivISO(), tomorrow]);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(board([]));
        renderBoard();

        const strip = await screen.findByRole('navigation', { name: 'День плану' });
        const pressed = await within(strip).findByRole('button', {
            name: 'Сьогодні, має свій план',
        });
        expect(pressed).toHaveAttribute('aria-pressed', 'true');
        expect(within(pressed).getByTestId('own-plan-dot')).toHaveClass('bg-accent-text');
        const other = within(strip).getByRole('button', { name: 'Завтра, має свій план' });
        expect(within(other).getByTestId('own-plan-dot')).toHaveClass('bg-accent');
    });

    it('never opens a day magnified past life size', async () => {
        signIn(5);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(board([card(1)], 2));
        const { container } = renderBoard();

        await waitFor(() =>
            expect(container.querySelector('[data-hall-item="person-1"]')).not.toBeNull(),
        );
        const camera = () =>
            container
                .querySelector('[role="application"] g[transform^="scale("]')
                ?.getAttribute('transform');
        expect(camera()).toMatch(/^scale\(1\) /);

        fireEvent.click(screen.getByRole('button', { name: 'Завтра' }));
        await waitFor(() =>
            expect(personnelApi.getBoard).toHaveBeenCalledWith(daysBeforeISO(todayKyivISO(), -1)),
        );
        await waitFor(() =>
            expect(container.querySelector('[data-hall-item="person-1"]')).not.toBeNull(),
        );
        expect(camera()).toMatch(/^scale\(1\) /);
    });

    it('keeps both lists while the inspector is open and moves the card the table no longer names', async () => {
        signIn(5);
        vi.mocked(personnelApi.getTables).mockResolvedValue({
            tables: [TABLE],
            posts: [{ code: 'solderer', label_uk: 'Паяльщик' }],
        });
        const table = desk({ people: [1] });
        const seated = card(1, { ...slotFor(table, 0), z: 1 });
        vi.mocked(personnelApi.getBoard).mockResolvedValue(board([table, seated], 2));
        const { container } = renderBoard();

        await waitFor(() =>
            expect(container.querySelector('[data-hall-item="workplace-1"]')).not.toBeNull(),
        );
        const shape = container.querySelector('[data-hall-item="workplace-1"]');
        if (!shape) throw new Error('no table card');
        fireEvent.pointerDown(shape, { button: 0, clientX: 10, clientY: 10, pointerId: 1 });
        fireEvent.pointerUp(shape, { button: 0, clientX: 10, clientY: 10, pointerId: 1 });
        const personX = () =>
            container.querySelector('[data-hall-item="person-1"]')?.getAttribute('x');

        fireEvent.click(await screen.findByRole('radio', { name: 'Посади…' }));
        // The chip says «Будь-хто» beside the radio of that name.
        expect(screen.queryByText('Закріплено: Бондар І. П.')).not.toBeInTheDocument();
        expect(screen.getAllByText('Будь-хто')).toHaveLength(2);
        // Beside the table card, still on the board.
        expect(personX()).toBe(String(table.x + table.w + 20));
        fireEvent.click(screen.getByRole('checkbox', { name: 'Паяльщик' }));
        expect(screen.getByText('Лише: Паяльщик')).toBeInTheDocument();

        fireEvent.click(screen.getByRole('radio', { name: 'Люди…' }));
        expect(screen.getByText('Закріплено: Бондар І. П.')).toBeInTheDocument();
        expect(personX()).toBe(String(seated.x));

        fireEvent.click(screen.getByRole('radio', { name: 'Посади…' }));
        expect(screen.getByText('Лише: Паяльщик')).toBeInTheDocument();
        expect(screen.getByRole('checkbox', { name: 'Паяльщик' })).toBeChecked();
    });
});

/**
 * «Я-1», «Я-2», «Я-5a» (17.10.2026): the hall's scheme lies under every plan,
 * a table on it is the plan's card without any button, «Люди» seats over the
 * locked scheme, «Схема» draws it with its own save, and «Очистити план».
 */
describe('PersonnelBoard over the hall’s scheme', () => {
    const SCHEME_RIGHTS = ['access_control_panel', 'view_all_logs', 'manage_production'];
    const TABLE = {
        id: 7,
        code: 's1_1',
        label_uk: 'Пайка 1_1',
        station_kind: 'soldering',
        is_active: true,
        hall: { x: 400, y: 0, w: 40, h: 40 },
    };
    const ZONE: HallItem = {
        id: 'zone-1',
        kind: 'zone',
        x: 0,
        y: -200,
        w: 800,
        h: 400,
        z: 0,
        payload: { label: 'Пайка', letter: 's', posts: [] },
    };
    const hallTable = (over: Partial<HallItem['payload']>, id = 'h-1'): HallItem => ({
        id,
        kind: 'workplace',
        x: 400,
        y: 0,
        w: 40,
        h: 40,
        z: 1,
        payload: over,
    });
    const withScheme = (items: PersonnelItem[], scheme: HallItem[], version = 3): Board => ({
        ...board(items, version),
        scheme: { version: 5, items: scheme },
    });
    const svg = (container: HTMLElement) => {
        const found = container.querySelector('svg[role="application"]');
        if (!found) throw new Error('no canvas');
        return found;
    };
    const drag = (container: HTMLElement, id: string, dx: number, dy: number) => {
        const target = container.querySelector(`[data-hall-item="${id}"]`);
        if (!target) throw new Error(`no ${id}`);
        fireEvent.pointerDown(target, { button: 0, clientX: 100, clientY: 100, pointerId: 1 });
        fireEvent.pointerMove(svg(container), {
            clientX: 100 + dx,
            clientY: 100 + dy,
            pointerId: 1,
        });
        fireEvent.pointerUp(svg(container), { clientX: 100 + dx, clientY: 100 + dy, pointerId: 1 });
    };

    afterEach(() => {
        window.history.replaceState(null, '', '/');
        window.localStorage.removeItem('personnel_board_mode');
    });

    it('draws the scheme under the plan and every table on it as a card, with no button to take them', async () => {
        signIn(5);
        vi.mocked(personnelApi.getTables).mockResolvedValue({ tables: [TABLE], posts: [] });
        vi.mocked(personnelApi.getBoard).mockResolvedValue(
            withScheme([], [ZONE, hallTable({ workplace_id: 7 })]),
        );
        const { container } = renderBoard();

        await waitFor(() =>
            expect(container.querySelector('[data-hall-item="table-7"]')).not.toBeNull(),
        );
        const shape = container.querySelector('[data-hall-item="table-7"]');
        expect([shape?.getAttribute('x'), shape?.getAttribute('y')]).toEqual(['400', '0']);
        expect(await screen.findByText('s1_1')).toBeInTheDocument();
        // The zone is drawn under, untouchable.
        expect(screen.getByTestId('passive-layer')).toHaveTextContent('Пайка · s');
        expect(
            screen.queryByRole('button', { name: 'Взяти столи з плану залу' }),
        ).not.toBeInTheDocument();
    });

    it('picks a table card in «Люди» but never drags it', async () => {
        signIn(5);
        vi.mocked(personnelApi.getTables).mockResolvedValue({ tables: [TABLE], posts: [] });
        vi.mocked(personnelApi.getBoard).mockResolvedValue(
            withScheme([], [hallTable({ workplace_id: 7 })]),
        );
        const { container } = renderBoard();

        await waitFor(() =>
            expect(container.querySelector('[data-hall-item="table-7"]')).not.toBeNull(),
        );
        drag(container, 'table-7', 200, 120);

        expect(await screen.findByText('Хто може сісти')).toBeInTheDocument();
        expect(container.querySelector('[data-hall-item="table-7"]')?.getAttribute('x')).toBe(
            '400',
        );
        expect(screen.getByRole('button', { name: 'Очистити стіл' })).toBeInTheDocument();
    });

    it('lists a card whose table left the scheme, keeping its box', async () => {
        signIn(5);
        vi.mocked(personnelApi.getTables).mockResolvedValue({ tables: [TABLE], posts: [] });
        const kept: PersonnelItem = {
            id: 'workplace-1',
            kind: 'workplace',
            x: 1200,
            y: 40,
            w: 200,
            h: 200,
            z: 0,
            payload: { workplace_id: 7, people: [1], posts: [], note: null },
        };
        vi.mocked(personnelApi.getBoard).mockResolvedValue(withScheme([kept], [ZONE]));
        const { container } = renderBoard();

        expect(await screen.findByTestId('off-scheme')).toHaveTextContent(
            'Поза схемою: 1 — Пайка 1_1',
        );
        expect(container.querySelector('[data-hall-item="workplace-1"]')?.getAttribute('x')).toBe(
            '1200',
        );
    });

    it('seats a person on a table still on paper by a drop', async () => {
        vi.useFakeTimers({ shouldAdvanceTime: true });
        signIn(5);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(
            withScheme([card(1)], [hallTable({ planned_code: 'p1_1', label_uk: 'Упаковка 1_1' })]),
        );
        vi.mocked(personnelApi.saveBoard).mockImplementation((version, items) =>
            Promise.resolve(board(items, version + 1)),
        );
        const { container } = renderBoard();

        await waitFor(() =>
            expect(container.querySelector('[data-hall-item="stub-p1_1"]')).not.toBeNull(),
        );
        // The person card's centre (80, 40) onto the stub's (420, 20); the camera is life size.
        drag(container, 'person-1', 340, -20);
        await act(async () => {
            await vi.advanceTimersByTimeAsync(AUTOSAVE_DEBOUNCE_MS);
        });

        const [, items] = vi.mocked(personnelApi.saveBoard).mock.calls[0] ?? [];
        expect(items).toContainEqual(
            expect.objectContaining({
                kind: 'workplace',
                payload: { planned_code: 'p1_1', people: [1], posts: [], note: null },
            }),
        );
        // Seated, he is drawn on the table rather than as a card of his own.
        expect(container.querySelector('[data-hall-item="person-1"]')).toBeNull();
    });

    it('saves nothing by itself on a day that runs on «Типовий план», a card on paper included', async () => {
        // «Я» review D2, D3: the re-key is the server's, in the scheme's save.
        vi.useFakeTimers({ shouldAdvanceTime: true });
        signIn(5);
        vi.mocked(personnelApi.getTables).mockResolvedValue({
            tables: [{ ...TABLE, id: 9, code: 'p1_1', label_uk: 'Упаковка 1_1' }],
            posts: [],
        });
        const stub: PersonnelItem = {
            id: 'workplace-1',
            kind: 'workplace',
            x: 400,
            y: 0,
            w: 40,
            h: 40,
            z: 0,
            payload: { planned_code: 'p1_1', people: [1], posts: [], note: null },
        };
        vi.mocked(personnelApi.getBoard).mockResolvedValue({
            ...withScheme([stub], [hallTable({ workplace_id: 9 })], 0),
            key: `personnel_${todayKyivISO().replaceAll('-', '_')}`,
            from_default: true,
        });
        renderBoard();

        await waitFor(() => expect(personnelApi.getTables).toHaveBeenCalled());
        await act(async () => {
            await vi.advanceTimersByTimeAsync(AUTOSAVE_DEBOUNCE_MS * 3);
        });

        expect(personnelApi.saveBoard).not.toHaveBeenCalled();
        expect(screen.getByText(/Цей день іде за типовим планом/)).toBeInTheDocument();
    });

    it('keeps the scheme being drawn when the section is left and opened again', async () => {
        // «Я» review D4: the panel unmounts the board on another section.
        signIn(6, SCHEME_RIGHTS);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(withScheme([], []));
        const first = renderBoard();

        fireEvent.click(await screen.findByRole('button', { name: 'Схема' }));
        fireEvent.click(screen.getByRole('button', { name: 'Стелаж' }));
        expect(screen.getByText('Схему не збережено: змін 1')).toBeInTheDocument();
        first.unmount();

        const second = renderBoard();

        expect(await screen.findByText('Схему не збережено: змін 1')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Зберегти схему' })).toBeEnabled();
        expect(second.container.querySelector('[data-hall-item="rack-1"]')).not.toBeNull();
    });

    it('fills a reserved table with its zone’s tint and marks who sits there now', async () => {
        signIn(5);
        vi.mocked(personnelApi.getTables).mockResolvedValue({ tables: [TABLE], posts: [] });
        const amber: HallItem = { ...ZONE, payload: { ...ZONE.payload, color: 'amber' } };
        const seated: PersonnelItem = {
            id: 'table-7',
            kind: 'workplace',
            x: 400,
            y: 0,
            w: 80,
            h: 40,
            z: 0,
            payload: { workplace_id: 7, people: [1], posts: [], note: null },
        };
        vi.mocked(personnelApi.getBoard).mockResolvedValue({
            ...withScheme([seated], [amber, { ...hallTable({ workplace_id: 7 }), w: 80 }]),
            live: { '7': { full_name: 'Шевчук Олег', since: null } },
        });
        const { container } = renderBoard();

        await screen.findByText('s1_1');
        const face = container.querySelector('[data-table-state="on"]');
        expect(face).toHaveAttribute('data-reserved');
        expect(face?.getAttribute('style')).toContain('var(--p-zone-amber)');
        expect(face).toHaveTextContent('Бондар');
        expect(face).toHaveTextContent('зараз: Шевчук');
    });

    it('prints a page per zone, each with its own zone in the legend', async () => {
        signIn(5);
        const print = vi.spyOn(window, 'print').mockImplementation(() => undefined);
        const welding: HallItem = {
            ...ZONE,
            id: 'zone-2',
            y: 400,
            payload: { label: 'Зварка', letter: 'w', posts: [], color: 'sky' },
        };
        vi.mocked(personnelApi.getBoard).mockResolvedValue(withScheme([], [ZONE, welding]));
        renderBoard();

        fireEvent.click(await screen.findByRole('button', { name: /Друкувати/ }));
        fireEvent.click(screen.getByRole('menuitem', { name: 'Кожна зона на окремій сторінці' }));
        act(() => {
            window.dispatchEvent(new Event('beforeprint'));
        });

        const pages = [...document.body.querySelectorAll('[data-testid="print-page"]')];
        expect(pages).toHaveLength(2);
        expect(pages[0]).toHaveTextContent('— Пайка');
        expect(pages[1]).toHaveTextContent('— Зварка');
        const zonesOf = (page: Element) =>
            within(page as HTMLElement)
                .getByRole('list', { name: 'Зони' })
                .querySelectorAll('li');
        expect(pages.map((page) => [...zonesOf(page)].map((li) => li.textContent))).toEqual([
            ['Пайка'],
            ['Зварка'],
        ]);
        act(() => {
            window.dispatchEvent(new Event('afterprint'));
        });
        print.mockRestore();
    });

    it('lists in the legend only the zones the scheme has', async () => {
        signIn(5);
        const print = vi.spyOn(window, 'print').mockImplementation(() => undefined);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(withScheme([], [ZONE]));
        renderBoard();

        await screen.findByRole('button', { name: /Друкувати/ });
        act(() => {
            window.dispatchEvent(new Event('beforeprint'));
        });

        const legend = within(document.body).getByRole('list', { name: 'Зони' });
        expect([...legend.querySelectorAll('li')].map((li) => li.textContent)).toEqual(['Пайка']);
        // The scale is said once on paper, in the header, not again on the canvas.
        const sheet = document.body.querySelector('.personnel-print');
        expect(sheet?.querySelectorAll('[data-testid="scale-note"]')).toHaveLength(0);
        expect(sheet?.textContent?.split('1 клітинка = 0,5 м')).toHaveLength(2);
        act(() => {
            window.dispatchEvent(new Event('afterprint'));
        });
        print.mockRestore();
    });

    it('prints a page for each of two zones that share a name', async () => {
        signIn(5);
        const print = vi.spyOn(window, 'print').mockImplementation(() => undefined);
        const twin: HallItem = { ...ZONE, id: 'zone-2', y: 400 };
        vi.mocked(personnelApi.getBoard).mockResolvedValue(withScheme([], [ZONE, twin]));
        renderBoard();

        fireEvent.click(await screen.findByRole('button', { name: /Друкувати/ }));
        fireEvent.click(screen.getByRole('menuitem', { name: 'Кожна зона на окремій сторінці' }));
        act(() => {
            window.dispatchEvent(new Event('beforeprint'));
        });

        const pages = [...document.body.querySelectorAll('[data-testid="print-page"]')];
        expect(pages).toHaveLength(2);
        expect(pages.every((page) => page.textContent?.includes('— Пайка'))).toBe(true);
        act(() => {
            window.dispatchEvent(new Event('afterprint'));
        });
        print.mockRestore();
    });

    it('walks the print menu by keys, closes it on Escape and on a press outside', async () => {
        signIn(5);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(withScheme([], [ZONE]));
        renderBoard();

        const opener = await screen.findByRole('button', { name: /Друкувати/ });
        fireEvent.click(opener);
        const menu = screen.getByRole('menu', { name: 'Що друкувати' });
        const whole = within(menu).getByRole('menuitem', { name: 'Вся схема' });
        const zones = within(menu).getByRole('menuitem', {
            name: 'Кожна зона на окремій сторінці',
        });
        await waitFor(() => expect(whole).toHaveFocus());
        fireEvent.keyDown(menu, { key: 'ArrowDown' });
        expect(zones).toHaveFocus();
        fireEvent.keyDown(menu, { key: 'ArrowDown' });
        expect(whole).toHaveFocus();
        fireEvent.keyDown(menu, { key: 'End' });
        expect(zones).toHaveFocus();
        fireEvent.keyDown(menu, { key: 'Escape' });
        expect(screen.queryByRole('menu')).not.toBeInTheDocument();
        expect(opener).toHaveFocus();

        fireEvent.click(opener);
        expect(screen.getByRole('menu')).toBeInTheDocument();
        fireEvent.pointerDown(document.body);
        await waitFor(() => expect(screen.queryByRole('menu')).not.toBeInTheDocument());
    });

    it('drops a kept scheme draft drawn over an older version, and says so in one line', async () => {
        // «Я» review D4: the draft is given back only over the version it was drawn on.
        signIn(6, SCHEME_RIGHTS);
        const rack: HallItem = { ...ZONE, id: 'rack-1', kind: 'rack', payload: {} };
        keepScheme({ base: 4, items: [rack], changes: 1 });
        vi.mocked(personnelApi.getBoard).mockResolvedValue(withScheme([], []));
        const { container } = renderBoard();

        expect(await screen.findByText(DRAFT_DROPPED)).toBeInTheDocument();
        expect(DRAFT_DROPPED).toBe('Схему змінили після вашої чернетки — чернетку не відновлено');
        fireEvent.click(screen.getByRole('button', { name: 'Схема' }));
        expect(screen.queryByText(/Схему не збережено/)).not.toBeInTheDocument();
        expect(container.querySelector('[data-hall-item="rack-1"]')).toBeNull();
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });

    it('fills the scheme behind a confirm with no typed counts, then says the server’s', async () => {
        signIn(6, SCHEME_RIGHTS);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(withScheme([], []));
        vi.mocked(productionApi.seedHall).mockResolvedValue({
            key: 'hall',
            version: 6,
            items: [ZONE],
            updated_by_name: 'Шпак Ж.',
            updated_at: null,
            seeded: { created: 56, linked: 0, tables: 56, planned: 44 },
        });
        renderBoard();

        fireEvent.click(await screen.findByRole('button', { name: 'Схема' }));
        fireEvent.click(screen.getByRole('button', { name: 'Заповнити з книги залу' }));
        const dialog = await screen.findByRole('dialog');
        expect(dialog.textContent).not.toMatch(/\d/);
        fireEvent.click(within(dialog).getByRole('button', { name: 'Заповнити схему' }));

        expect(await screen.findByTestId('seed-note')).toHaveTextContent(
            'Схему заповнено: 100 столів — 56 у списку столів (створено вимкненими 56), 44 заготовки.',
        );
        expect(productionApi.seedHall).toHaveBeenCalledWith(undefined);
    });

    it('refuses `?mode=scheme` below rank 5 like the board itself', () => {
        window.history.replaceState(null, '', '/personnel?mode=scheme');
        signIn(4, SCHEME_RIGHTS);
        renderBoard();

        expect(screen.getByRole('alert')).toHaveTextContent(BOARD_REFUSAL);
        expect(screen.queryByRole('group', { name: 'Режим розподілу' })).not.toBeInTheDocument();
        expect(personnelApi.getBoard).not.toHaveBeenCalled();
    });

    it('greys «Схема» out at rank 5 without the hall’s right, and says why', async () => {
        signIn(5);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(withScheme([], []));
        renderBoard();

        const modes = await screen.findByRole('group', { name: 'Режим розподілу' });
        expect(within(modes).getByRole('button', { name: 'Схема' })).toBeDisabled();
        expect(within(modes).getByRole('button', { name: 'Люди' })).toHaveAttribute(
            'aria-pressed',
            'true',
        );
        expect(screen.getByText(SCHEME_LOCKED)).toBeVisible();
        expect(SCHEME_LOCKED).toBe('Схему залу змінює керівник зміни і вище');
    });

    it('opens in «Схема» from `?mode=scheme` for whoever holds the hall’s right', async () => {
        window.history.replaceState(null, '', '/personnel?mode=scheme');
        signIn(5, SCHEME_RIGHTS);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(withScheme([], [ZONE]));
        renderBoard();

        expect(await screen.findByRole('button', { name: 'Зберегти схему' })).toBeDisabled();
        expect(screen.getByRole('button', { name: 'Схема' })).toHaveAttribute(
            'aria-pressed',
            'true',
        );
        expect(screen.getByRole('button', { name: 'Перезаповнити зі схеми заводу' })).toBeEnabled();
        expect(screen.queryByRole('button', { name: /Додати людину/ })).not.toBeInTheDocument();
    });

    it('draws a zone in «Схема» and saves the scheme with its version', async () => {
        signIn(6, SCHEME_RIGHTS);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(withScheme([], []));
        vi.mocked(productionApi.saveHall).mockImplementation((version, items) =>
            Promise.resolve({
                key: 'hall',
                version: version + 1,
                items,
                updated_by_name: 'Шпак Ж.',
                updated_at: null,
            }),
        );
        const { container } = renderBoard();

        fireEvent.click(await screen.findByRole('button', { name: 'Схема' }));
        expect(screen.getByRole('button', { name: 'Заповнити з книги залу' })).toBeEnabled();
        fireEvent.click(screen.getByRole('button', { name: 'Зона' }));
        expect(container.querySelector('[data-hall-item="zone-1"]')).not.toBeNull();
        expect(screen.getByText('Посади за замовчуванням')).toBeInTheDocument();
        fireEvent.click(screen.getByRole('button', { name: 'Зберегти схему' }));

        await waitFor(() => expect(productionApi.saveHall).toHaveBeenCalledTimes(1));
        const [version, items] = vi.mocked(productionApi.saveHall).mock.calls[0] ?? [];
        expect(version).toBe(5);
        expect(items).toEqual([expect.objectContaining({ id: 'zone-1', kind: 'zone' })]);
        await waitFor(() => expect(screen.getByText('Схема: версія 6')).toBeInTheDocument());
    });

    it('says who saved the scheme first and reloads it on «Оновити»', async () => {
        signIn(6, SCHEME_RIGHTS);
        const sentence =
            'Схему вже зберіг Шпак Ж. о 08:05 17.10 (версія 6). Ваші зміни не записано.';
        vi.mocked(personnelApi.getBoard).mockResolvedValue(withScheme([], []));
        vi.mocked(productionApi.saveHall).mockRejectedValue(
            new ApiError(409, { detail: sentence, code: 'stale_version' }),
        );
        renderBoard();

        fireEvent.click(await screen.findByRole('button', { name: 'Схема' }));
        fireEvent.click(screen.getByRole('button', { name: 'Напис' }));
        fireEvent.click(screen.getByRole('button', { name: 'Зберегти схему' }));

        const banner = await screen.findByRole('alert');
        expect(banner).toHaveTextContent(sentence);
        const calls = vi.mocked(personnelApi.getBoard).mock.calls.length;
        fireEvent.click(within(banner).getByRole('button', { name: 'Оновити' }));
        await waitFor(() =>
            expect(vi.mocked(personnelApi.getBoard).mock.calls.length).toBeGreaterThan(calls),
        );
        await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
    });

    it('cancels the scheme’s changes behind a confirm', async () => {
        signIn(6, SCHEME_RIGHTS);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(withScheme([], []));
        const { container } = renderBoard();

        fireEvent.click(await screen.findByRole('button', { name: 'Схема' }));
        fireEvent.click(screen.getByRole('button', { name: 'Стелаж' }));
        expect(container.querySelector('[data-hall-item="rack-1"]')).not.toBeNull();
        fireEvent.click(screen.getByRole('button', { name: 'Скасувати зміни' }));
        const dialog = await screen.findByRole('dialog');
        fireEvent.click(within(dialog).getByRole('button', { name: 'Скасувати зміни' }));

        await waitFor(() =>
            expect(container.querySelector('[data-hall-item="rack-1"]')).toBeNull(),
        );
        expect(productionApi.saveHall).not.toHaveBeenCalled();
    });

    it('asks before leaving «Схема» with changes not saved', async () => {
        signIn(6, SCHEME_RIGHTS);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(withScheme([], []));
        renderBoard();

        fireEvent.click(await screen.findByRole('button', { name: 'Схема' }));
        fireEvent.click(screen.getByRole('button', { name: 'Фідер' }));
        fireEvent.click(screen.getByRole('button', { name: 'Люди' }));
        const dialog = await screen.findByRole('dialog');
        expect(dialog).toHaveTextContent('Вийти зі схеми без збереження?');
        fireEvent.click(within(dialog).getByRole('button', { name: 'Повернутися до схеми' }));

        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
        expect(screen.getByRole('button', { name: 'Зберегти схему' })).toBeEnabled();
    });

    it('clears the plan behind a confirm and keeps the scheme', async () => {
        vi.useFakeTimers({ shouldAdvanceTime: true });
        signIn(5);
        vi.mocked(personnelApi.getBoard).mockResolvedValue(
            withScheme([card(1)], [ZONE, hallTable({ workplace_id: 7 })]),
        );
        vi.mocked(personnelApi.saveBoard).mockImplementation((version, items) =>
            Promise.resolve(board(items, version + 1)),
        );
        renderBoard();

        fireEvent.click(await screen.findByRole('button', { name: 'Очистити план' }));
        const dialog = await screen.findByRole('dialog');
        expect(dialog).toHaveTextContent(
            `Очистити план на ${todayKyivISO().split('-').reverse().join('.')}?`,
        );
        expect(dialog).toHaveTextContent(
            'Люди, примітки й правила столів зникнуть; схема залу лишиться.',
        );
        expect(personnelApi.saveBoard).not.toHaveBeenCalled();
        fireEvent.click(within(dialog).getByRole('button', { name: 'Очистити план' }));

        expect(await screen.findByText(/План на .* очищено/)).toBeInTheDocument();
        await act(async () => {
            await vi.advanceTimersByTimeAsync(AUTOSAVE_DEBOUNCE_MS);
        });
        expect(personnelApi.saveBoard).toHaveBeenCalledWith(3, [], todayKyivISO());
        expect(screen.getByTestId('passive-layer')).toHaveTextContent('Пайка · s');
    });
});
