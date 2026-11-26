import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { foremanApi } from '@/api/foreman.api';
import { ApiError } from '@/api/client';
import {
    productionApi,
    type BindResult,
    type SeatablePerson,
    type Workplace,
} from '@/api/production.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import ProductionPanel from './ProductionPanel';
import {
    DAY,
    emptyDashboard,
    emptyDiscarded,
    emptyErasable,
    emptyErased,
    emptyPrinted,
} from './productionFixtures';

vi.mock('@/api/production.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/production.api')>();
    return {
        ...actual,
        productionApi: {
            ...actual.productionApi,
            getDashboard: vi.fn(),
            getWorkplaces: vi.fn(),
            createWorkplace: vi.fn(),
            updateWorkplace: vi.fn(),
            getSettings: vi.fn(),
            setCurrentBattery: vi.fn(),
            getTablePrinters: vi.fn(),
            getPostOptions: vi.fn(),
            getPrinted: vi.fn(),
            getDiscarded: vi.fn(),
            getErased: vi.fn(),
            getErasable: vi.fn(),
            getSeatable: vi.fn(),
            seat: vi.fn(),
            releaseTable: vi.fn(),
            setIdleThreshold: vi.fn(),
            setPickMode: vi.fn(),
        },
    };
});
vi.mock('@/api/foreman.api', () => ({ foremanApi: { getActiveBatteries: vi.fn() } }));
vi.mock('@/hooks/useStationChannel', () => ({ useStationChannel: vi.fn(() => false) }));

function renderPanel(canManage: boolean, canErase = false) {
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
    return render(<ProductionPanel attDate={DAY} canManage={canManage} canErase={canErase} />, {
        wrapper,
    });
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(productionApi.getDashboard).mockResolvedValue(emptyDashboard());
    vi.mocked(productionApi.getSettings).mockResolvedValue({ current_battery: null });
    vi.mocked(foremanApi.getActiveBatteries).mockResolvedValue([]);
    // The «Столи» tab also carries the printed card and the label bin; this
    // file is about neither, so they are answered with empty days rather
    // than left to reach the network.
    vi.mocked(productionApi.getPrinted).mockResolvedValue(emptyPrinted());
    vi.mocked(productionApi.getDiscarded).mockResolvedValue(emptyDiscarded());
    vi.mocked(productionApi.getErased).mockResolvedValue(emptyErased());
    vi.mocked(productionApi.getErasable).mockResolvedValue(emptyErasable());
    vi.mocked(productionApi.getTablePrinters).mockResolvedValue({
        printers: [
            { id: 4, label_uk: 'Принтер столу «Складання 1»', is_active: true },
            { id: 9, label_uk: 'Принтер столу «Складання 2»', is_active: false },
        ],
        fallback_label: 'Принтер цеху',
    });
    vi.mocked(productionApi.getPostOptions).mockResolvedValue([
        { code: 'welder', label_uk: 'Зварник', is_trainee: false, trade: 'welder' },
        { code: 'solderer', label_uk: 'Паяльник', is_trainee: false, trade: 'solderer' },
        {
            code: 'connector_solderer',
            label_uk: 'Паяльник конекторів',
            is_trainee: false,
            trade: 'solderer',
        },
        { code: 'packer', label_uk: 'Пакувальник', is_trainee: false, trade: null },
    ]);
    vi.mocked(productionApi.getWorkplaces).mockResolvedValue([
        {
            id: 1,
            code: 'weld_1',
            station_kind: 'welding',
            label_uk: 'Зварювання 1',
            is_active: true,
            first_on_at: null,
            can_delete: false,
            allowed_posts: null,
            binding: {
                worker_id: 4,
                full_name: 'Коваль Марія',
                post_label: 'Зварник',
                photo_version: null,
                bound_at: '2026-09-11T05:02:00Z',
            },
            printer_id: null,
            printer_label: null,
        },
    ]);
    vi.mocked(productionApi.createWorkplace).mockResolvedValue({
        id: 2,
        code: 'sold_1',
        station_kind: 'soldering',
        label_uk: 'Паяння 1',
        is_active: true,
        first_on_at: null,
        can_delete: false,
        allowed_posts: null,
        item: null,
        hall: {
            key: 'hall',
            version: 1,
            items: [],
            updated_by_name: null,
            updated_at: null,
        },
        notice: null,
    });
});

describe('WorkplacesCard', () => {
    it('is not there without manage_production', async () => {
        renderPanel(false);

        await waitFor(() => expect(productionApi.getDashboard).toHaveBeenCalled());
        expect(screen.queryByRole('tab', { name: 'Столи' })).not.toBeInTheDocument();
        expect(productionApi.getWorkplaces).not.toHaveBeenCalled();
    });

    it('lists the tables with who holds each, links the QR sheet and adds a table', async () => {
        renderPanel(true);

        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));

        expect(await screen.findByText('Зварювання 1')).toBeInTheDocument();
        expect(screen.getByText('Коваль Марія')).toBeInTheDocument();
        expect(screen.getByText('з 08:02')).toBeInTheDocument();
        expect(screen.getByRole('link', { name: 'Відкрити аркуш QR-кодів' })).toHaveAttribute(
            'href',
            expect.stringMatching(/^\/api\/v1\/production\/workplaces\/qr-sheet\.png/),
        );

        await userEvent.type(screen.getByLabelText('Код'), 'sold_1');
        await userEvent.type(screen.getByLabelText('Назва на станції'), 'Паяння 1');
        await userEvent.selectOptions(screen.getByLabelText('Етап'), 'soldering');
        await userEvent.click(screen.getByRole('button', { name: 'Додати стіл' }));

        await waitFor(() =>
            expect(productionApi.createWorkplace).toHaveBeenCalledWith({
                code: 'sold_1',
                station_kind: 'soldering',
                label_uk: 'Паяння 1',
            }),
        );
    });

    it('splits the sheet into pages once the shop outgrows one', async () => {
        // 36 tables that scan and one switched off: 35 cards on the first
        // sheet, one on the second, and the dead table on neither — so it
        // cannot add a page either.
        vi.mocked(productionApi.getWorkplaces).mockResolvedValue(
            Array.from({ length: 37 }, (_, index) => ({
                id: index + 1,
                code: `t_${index}`,
                station_kind: 'welding' as const,
                label_uk: `Стіл ${index + 1}`,
                is_active: index < 36,
                first_on_at: null,
                can_delete: false,
                allowed_posts: null,
                binding: null,
                printer_id: null,
                printer_label: null,
            })),
        );
        renderPanel(true);

        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));

        expect(await screen.findByRole('link', { name: 'Аркуш 1 з 2' })).toHaveAttribute(
            'href',
            expect.stringContaining('page=1'),
        );
        expect(screen.getByRole('link', { name: 'Аркуш 2 з 2' })).toHaveAttribute(
            'href',
            expect.stringContaining('page=2'),
        );
        expect(
            screen.queryByRole('link', { name: 'Відкрити аркуш QR-кодів' }),
        ).not.toBeInTheDocument();
    });

    it('flips one table without disturbing the row being edited', async () => {
        const sold: Workplace = {
            id: 2,
            code: 'sold_1',
            station_kind: 'soldering',
            label_uk: 'Паяння 1',
            is_active: true,
            first_on_at: null,
            can_delete: false,
            allowed_posts: null,
        };
        const [weld] = await productionApi.getWorkplaces();
        vi.mocked(productionApi.getWorkplaces).mockResolvedValue([
            weld!,
            { ...sold, binding: null, printer_id: null, printer_label: null },
        ]);
        let finish: (value: Workplace) => void = () => undefined;
        vi.mocked(productionApi.updateWorkplace).mockReturnValue(
            new Promise<Workplace>((resolve) => {
                finish = resolve;
            }),
        );
        renderPanel(true);

        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));
        await userEvent.click(await screen.findByRole('button', { name: 'Змінити стіл weld_1' }));
        const name = screen.getByLabelText('Назва столу weld_1');
        await userEvent.clear(name);
        await userEvent.type(name, 'Зварювання А');

        await userEvent.click(screen.getByRole('switch', { name: 'Стіл Паяння 1 увімкнено' }));
        expect(productionApi.updateWorkplace).toHaveBeenCalledWith(2, { is_active: false });

        // In flight, only its own switch waits; the other row's edit is untouched.
        expect(screen.getByRole('switch', { name: 'Стіл Паяння 1 увімкнено' })).toBeDisabled();
        expect(screen.getByRole('switch', { name: 'Стіл Зварювання 1 увімкнено' })).toBeEnabled();
        expect(screen.getByRole('button', { name: 'Зберегти' })).toBeEnabled();

        finish({ ...sold, is_active: false });

        await waitFor(() =>
            expect(screen.getByRole('switch', { name: 'Стіл Паяння 1 увімкнено' })).toBeEnabled(),
        );
        expect(screen.getByLabelText('Назва столу weld_1')).toHaveValue('Зварювання А');
    });

    it('names the occupant before it switches a busy table off', async () => {
        renderPanel(true);

        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));
        await screen.findByText('Зварювання 1');

        await userEvent.click(screen.getByRole('switch', { name: 'Стіл Зварювання 1 увімкнено' }));

        // Since «О-4» the switch-off releases the occupant and ends his station
        // session, and flipping it back on does not seat him again -- so the
        // question is asked before the request, not after it.
        const question = await screen.findByRole('dialog', { name: /Вимкнути стіл/ });
        expect(question).toHaveTextContent('Коваль Марія втратить це місце');
        expect(question).toHaveTextContent('Увімкнення столу назад його не поверне');
        expect(productionApi.updateWorkplace).not.toHaveBeenCalled();

        await userEvent.click(within(question).getByRole('button', { name: 'Вимкнути стіл' }));

        await waitFor(() =>
            expect(productionApi.updateWorkplace).toHaveBeenCalledWith(1, { is_active: false }),
        );
    });

    it('switches an empty table on without asking anything', async () => {
        vi.mocked(productionApi.getWorkplaces).mockResolvedValue([
            {
                id: 3,
                code: 'sold_2',
                station_kind: 'soldering',
                label_uk: 'Паяння 2',
                is_active: false,
                first_on_at: null,
                can_delete: false,
                allowed_posts: null,
                binding: null,
                printer_id: null,
                printer_label: null,
            },
        ]);
        renderPanel(true);

        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));
        await userEvent.click(
            await screen.findByRole('switch', { name: 'Стіл Паяння 2 увімкнено' }),
        );

        // Switching on spends nobody's seat, and the table is empty besides.
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
        await waitFor(() =>
            expect(productionApi.updateWorkplace).toHaveBeenCalledWith(3, { is_active: true }),
        );
    });
});

/**
 * Where a table's labels come out, and the sticker that names the table («М»).
 *
 * The select is the whole of «М-6» on this card: a table with a machine of its
 * own prints an arm's length from the person, a table without one prints in
 * the server room. Emptying the field does not read as what it does — the
 * labels do not stop, they move — so that one direction asks first and names
 * the machine that would print instead.
 *
 * The «Наклейка» link is the other half: a code is stored, an image is not, so
 * a sticker somebody scuffed is reprinted from the row it belongs to rather
 * than by running the whole plant's sheet again.
 */
describe('WorkplacesCard pointing a table at a printer', () => {
    /** The weld bench that ships in the fixture, plus an assembly table with a machine. */
    async function withAnAssemblyTable(printerId: number | null = 4) {
        const [weld] = await productionApi.getWorkplaces();
        vi.mocked(productionApi.getWorkplaces).mockResolvedValue([
            weld!,
            {
                id: 7,
                code: 'asm_1',
                station_kind: 'assembly',
                label_uk: 'Складання 1',
                is_active: true,
                first_on_at: null,
                can_delete: false,
                allowed_posts: null,
                binding: null,
                printer_id: printerId,
                printer_label: printerId === null ? null : 'Принтер столу «Складання 1»',
            },
        ]);
        vi.mocked(productionApi.updateWorkplace).mockResolvedValue({
            id: 7,
            code: 'asm_1',
            station_kind: 'assembly',
            label_uk: 'Складання 1',
            is_active: true,
            first_on_at: null,
            can_delete: false,
            allowed_posts: null,
        });
        renderPanel(true);
        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));
        return screen.findByLabelText('Принтер столу asm_1');
    }

    it('gives every table its own sticker to reprint', async () => {
        await withAnAssemblyTable();

        expect(await screen.findByRole('link', { name: 'Наклейка столу weld_1' })).toHaveAttribute(
            'href',
            '/api/v1/production/workplaces/1/qr.png',
        );
        expect(screen.getByRole('link', { name: 'Наклейка столу asm_1' })).toHaveAttribute(
            'href',
            '/api/v1/production/workplaces/7/qr.png',
        );
    });

    it('offers the machines to a table that mints labels and to no other', async () => {
        const select = await withAnAssemblyTable();

        expect(select).toHaveValue('4');
        // A switched-off machine is still listed and says so: a table pointed
        // at one must not silently lose its pointer on this screen.
        expect(
            screen.getByRole('option', { name: 'Принтер столу «Складання 2» (вимкнений)' }),
        ).toBeInTheDocument();
        expect(screen.queryByLabelText('Принтер столу weld_1')).toBeNull();
        expect(screen.getByText('не друкує етикетки виробів')).toBeInTheDocument();
    });

    it('moves a table to another machine without asking — walking to it is the undo', async () => {
        const select = await withAnAssemblyTable();

        await userEvent.selectOptions(select, '9');

        await waitFor(() =>
            expect(productionApi.updateWorkplace).toHaveBeenCalledWith(7, { printer_id: 9 }),
        );
        expect(screen.queryByRole('dialog')).toBeNull();
    });

    it('asks before taking the machine away, and names where the paper would come out', async () => {
        const select = await withAnAssemblyTable();

        await userEvent.selectOptions(select, '');

        const dialog = await screen.findByRole('dialog', { name: /Зняти принтер зі столу/ });
        expect(dialog).toHaveTextContent(
            'Етикетки столу «Складання 1» друкуватиме «Принтер цеху» у серверній',
        );
        expect(productionApi.updateWorkplace).not.toHaveBeenCalled();

        await userEvent.click(within(dialog).getByRole('button', { name: 'Зняти принтер' }));
        await waitFor(() =>
            expect(productionApi.updateWorkplace).toHaveBeenCalledWith(7, { printer_id: null }),
        );
    });

    it('does not ask a table that never had a machine of its own', async () => {
        const select = await withAnAssemblyTable(null);

        await userEvent.selectOptions(select, '4');

        await waitFor(() =>
            expect(productionApi.updateWorkplace).toHaveBeenCalledWith(7, { printer_id: 4 }),
        );
        expect(screen.queryByRole('dialog')).toBeNull();
    });

    it('offers no sticker for a table that is switched off', async () => {
        // A code never changes, so an old sticker keeps working — but a
        // switched-off table answers every scan with a refusal, and a freshly
        // laminated card for one is paper spent on it («О-9»).
        const [weld] = await productionApi.getWorkplaces();
        vi.mocked(productionApi.getWorkplaces).mockResolvedValue([
            weld!,
            {
                id: 8,
                code: 'weld_9',
                station_kind: 'welding',
                label_uk: 'Зварювання 9',
                is_active: false,
                first_on_at: null,
                can_delete: false,
                allowed_posts: null,
                binding: null,
                printer_id: null,
                printer_label: null,
            },
        ]);
        renderPanel(true);
        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));

        expect(
            await screen.findByRole('link', { name: 'Наклейка столу weld_1' }),
        ).toBeInTheDocument();
        expect(screen.queryByRole('link', { name: /Наклейка столу weld_9/ })).toBeNull();
        expect(
            screen.getByLabelText('Наклейка столу weld_9: стіл вимкнено — наклейка не друкується'),
        ).toHaveAttribute('aria-disabled', 'true');
    });
});

describe('WorkplacesCard, who works at a table', () => {
    /** Open «Хто працює» on the welding table the beforeEach block sets up. */
    async function openAccess() {
        renderPanel(true);
        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));
        await userEvent.click(
            await screen.findByRole('button', { name: 'Хто працює за столом weld_1' }),
        );
        return screen.findByRole('dialog', { name: /Хто працює за столом/ });
    }

    it('says a table nobody narrowed is open to everyone', async () => {
        renderPanel(true);
        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));

        expect(
            await screen.findByRole('button', { name: 'Хто працює за столом weld_1' }),
        ).toHaveTextContent('Будь-хто');
    });

    it('ticks what the server calls that trade, not a list written here', async () => {
        // The dictionary answers who is a solderer, so the preset reaches both
        // solderer posts and neither the welder nor the packer. What the save
        // then writes is the next test's business — this one is about the
        // dictionary, which is why the preset is not spelled out in the client.
        const dialog = await openAccess();

        await userEvent.click(within(dialog).getByRole('button', { name: 'Паяльники' }));

        expect(within(dialog).getByLabelText('Паяльник')).toBeChecked();
        expect(within(dialog).getByLabelText('Паяльник конекторів')).toBeChecked();
        expect(within(dialog).getByLabelText('Зварник')).not.toBeChecked();
        expect(within(dialog).getByLabelText('Пакувальник')).not.toBeChecked();
    });

    it('saves the ticked posts in the dictionary order, and says so afterwards', async () => {
        const dialog = await openAccess();
        vi.mocked(productionApi.updateWorkplace).mockResolvedValue({
            id: 1,
            code: 'weld_1',
            station_kind: 'welding',
            label_uk: 'Зварювання 1',
            is_active: true,
            first_on_at: null,
            can_delete: false,
            allowed_posts: ['welder', 'packer'],
        });

        // Ticked last, listed first: the row is read on two screens, and one
        // that reshuffles itself between edits reads as a different rule.
        await userEvent.click(within(dialog).getByLabelText('Пакувальник'));
        await userEvent.click(within(dialog).getByLabelText('Зварник'));
        await userEvent.click(within(dialog).getByRole('button', { name: 'Зберегти' }));

        await waitFor(() =>
            expect(productionApi.updateWorkplace).toHaveBeenCalledWith(1, {
                allowed_posts: ['welder', 'packer'],
            }),
        );
        expect(
            await screen.findByText('За столом «Зварювання 1» працюють: Зварник, Пакувальник.'),
        ).toBeInTheDocument();
    });

    it('asks before shutting out the person standing at the table', async () => {
        // «Коваль Марія» holds weld_1 as a «Зварник»; a solderers-only list
        // takes their next binding, and the panel cannot see them standing there.
        const dialog = await openAccess();

        await userEvent.click(within(dialog).getByRole('button', { name: 'Паяльники' }));
        await userEvent.click(within(dialog).getByRole('button', { name: 'Зберегти' }));

        const question = await screen.findByRole('dialog', { name: /Звузити доступ до столу/ });
        expect(question).toHaveTextContent('За столом зараз Коваль Марія (Зварник)');
        expect(question).toHaveTextContent('Нинішнє закріплення залишиться до кінця зміни');
        expect(productionApi.updateWorkplace).not.toHaveBeenCalled();

        await userEvent.click(within(question).getByRole('button', { name: 'Звузити доступ' }));
        await waitFor(() =>
            expect(productionApi.updateWorkplace).toHaveBeenCalledWith(1, {
                allowed_posts: ['solderer', 'connector_solderer'],
            }),
        );
    });

    it('asks nothing when the list still has the post of whoever is there', async () => {
        const dialog = await openAccess();
        vi.mocked(productionApi.updateWorkplace).mockResolvedValue({
            id: 1,
            code: 'weld_1',
            station_kind: 'welding',
            label_uk: 'Зварювання 1',
            is_active: true,
            first_on_at: null,
            can_delete: false,
            allowed_posts: ['welder'],
        });

        await userEvent.click(within(dialog).getByRole('button', { name: 'Зварники' }));
        await userEvent.click(within(dialog).getByRole('button', { name: 'Зберегти' }));

        await waitFor(() =>
            expect(productionApi.updateWorkplace).toHaveBeenCalledWith(1, {
                allowed_posts: ['welder'],
            }),
        );
        expect(screen.queryByRole('dialog', { name: /Звузити доступ до столу/ })).toBeNull();
    });

    it('reopens a narrowed table to everyone', async () => {
        vi.mocked(productionApi.getWorkplaces).mockResolvedValue([
            {
                id: 1,
                code: 'weld_1',
                station_kind: 'welding',
                label_uk: 'Зварювання 1',
                is_active: true,
                first_on_at: null,
                can_delete: false,
                allowed_posts: ['welder'],
                binding: null,
                printer_id: null,
                printer_label: null,
            },
        ]);
        vi.mocked(productionApi.updateWorkplace).mockResolvedValue({
            id: 1,
            code: 'weld_1',
            station_kind: 'welding',
            label_uk: 'Зварювання 1',
            is_active: true,
            first_on_at: null,
            can_delete: false,
            allowed_posts: null,
        });
        renderPanel(true);
        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));

        const cell = await screen.findByRole('button', { name: 'Хто працює за столом weld_1' });
        expect(cell).toHaveTextContent('Зварник');

        await userEvent.click(cell);
        const dialog = await screen.findByRole('dialog', { name: /Хто працює за столом/ });
        await userEvent.click(within(dialog).getByRole('button', { name: 'Будь-хто' }));
        await userEvent.click(within(dialog).getByRole('button', { name: 'Зберегти' }));

        // null, never an empty array: the column's own «anyone».
        await waitFor(() =>
            expect(productionApi.updateWorkplace).toHaveBeenCalledWith(1, { allowed_posts: null }),
        );
        expect(
            await screen.findByText('Стіл «Зварювання 1» відкрито для всіх посад.'),
        ).toBeInTheDocument();
    });
});

// --------------------------------------------------------------------------
// «Р-18»: seating somebody without a phone, releasing a table, the threshold
// --------------------------------------------------------------------------

const WELD: Workplace = {
    id: 1,
    code: 'weld_1',
    station_kind: 'welding',
    label_uk: 'Зварювання 1',
    is_active: true,
    first_on_at: null,
    can_delete: false,
    allowed_posts: null,
};

const SEATABLE: SeatablePerson[] = [
    {
        worker_id: 7,
        full_name: 'Бойко Іван',
        unique_code: '031',
        post_label: 'Зварник',
        workplace_code: null,
    },
    {
        worker_id: 8,
        full_name: 'Гнатюк Олена',
        unique_code: '044',
        post_label: 'Паяльник',
        workplace_code: 'sold_1',
    },
];

const MARIA = {
    worker_id: 4,
    full_name: 'Коваль Марія',
    post_label: 'Зварник',
    photo_version: null,
    bound_at: '2026-09-11T05:02:00Z',
};

const bound = (over: Partial<BindResult> = {}): BindResult => ({
    result: 'bound',
    binding: { ...MARIA, worker_id: 7, full_name: 'Бойко Іван' },
    workplace: WELD,
    occupant: null,
    moved_from: null,
    ...over,
});

describe("WorkplacesCard, seating on somebody's behalf", () => {
    beforeEach(() => {
        vi.mocked(productionApi.getSeatable).mockResolvedValue(SEATABLE);
    });

    async function openSeat(name: string) {
        renderPanel(true);
        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));
        await userEvent.click(await screen.findByRole('button', { name }));
        return screen.findByRole('dialog', { name: /Посадити за стіл/ });
    }

    it('lists who may be seated, says who holds another table, and finds by number', async () => {
        const dialog = await openSeat('Посадити за стіл weld_1');

        expect(await within(dialog).findByText('Бойко Іван')).toBeInTheDocument();
        expect(within(dialog).getByText('№ 031 · Зварник')).toBeInTheDocument();
        // Seating her here moves her: the foreman sees it before the tap.
        expect(within(dialog).getByText('зараз за столом sold_1')).toBeInTheDocument();

        await userEvent.type(
            within(dialog).getByLabelText('Пошук за прізвищем або номером'),
            '044',
        );
        expect(within(dialog).queryByText('Бойко Іван')).not.toBeInTheDocument();
        expect(within(dialog).getByText('Гнатюк Олена')).toBeInTheDocument();

        await userEvent.clear(within(dialog).getByLabelText('Пошук за прізвищем або номером'));
        await userEvent.type(within(dialog).getByLabelText('Пошук за прізвищем або номером'), 'Ящ');
        expect(within(dialog).getByText(/За запитом «Ящ» нікого немає/)).toBeInTheDocument();
    });

    it('asks, naming whoever sits there, and displaces exactly that person', async () => {
        vi.mocked(productionApi.seat)
            .mockResolvedValueOnce(bound({ result: 'occupied', binding: null, occupant: MARIA }))
            .mockResolvedValueOnce(bound());
        const dialog = await openSeat('Посадити за стіл weld_1');

        await userEvent.click(await within(dialog).findByText('Бойко Іван'));

        const question = await screen.findByRole('dialog', {
            name: 'За столом «Зварювання 1» зараз Коваль Марія',
        });
        expect(question).toHaveTextContent('Посадити сюди Бойко Іван?');
        expect(productionApi.seat).toHaveBeenCalledTimes(1);
        expect(productionApi.seat).toHaveBeenLastCalledWith('weld_1', 7, undefined, undefined);

        await userEvent.click(within(question).getByRole('button', { name: 'Пересадити' }));

        await waitFor(() =>
            expect(productionApi.seat).toHaveBeenLastCalledWith('weld_1', 7, true, 4),
        );
        expect(await screen.findByText('Бойко Іван за столом «Зварювання 1».')).toBeInTheDocument();
    });

    it('seats at once where nobody sits, and names the table it emptied', async () => {
        vi.mocked(productionApi.getWorkplaces).mockResolvedValue([
            { ...WELD, binding: null, printer_id: null, printer_label: null },
        ]);
        vi.mocked(productionApi.seat).mockResolvedValue(
            bound({ moved_from: { code: 'sold_1', label_uk: 'Паяння 1' } }),
        );
        const dialog = await openSeat('Посадити за стіл weld_1');

        await userEvent.click(await within(dialog).findByText('Бойко Іван'));

        expect(
            await screen.findByText(
                'Бойко Іван за столом «Зварювання 1». Стіл «Паяння 1» звільнено.',
            ),
        ).toBeInTheDocument();
        expect(productionApi.seat).toHaveBeenCalledTimes(1);
    });

    it('says the table changed hands between the question and the answer', async () => {
        vi.mocked(productionApi.seat)
            .mockResolvedValueOnce(bound({ result: 'occupied', binding: null, occupant: MARIA }))
            .mockResolvedValueOnce(
                bound({
                    result: 'occupied',
                    binding: null,
                    occupant: { ...MARIA, worker_id: 9, full_name: 'Шпак Жанна' },
                }),
            );
        const dialog = await openSeat('Посадити за стіл weld_1');
        await userEvent.click(await within(dialog).findByText('Бойко Іван'));
        const question = await screen.findByRole('dialog', { name: /зараз Коваль Марія/ });
        await userEvent.click(within(question).getByRole('button', { name: 'Пересадити' }));

        expect(
            await screen.findByText(/За столом «Зварювання 1» тепер Шпак Жанна/),
        ).toBeInTheDocument();
    });

    it('puts the refusal of a narrowed table on the card, word for word', async () => {
        vi.mocked(productionApi.seat).mockRejectedValue(
            new ApiError(409, { detail: 'За столом «Зварювання 1» працюють лише: Зварник.' }),
        );
        const dialog = await openSeat('Посадити за стіл weld_1');

        await userEvent.click(await within(dialog).findByText('Гнатюк Олена'));

        expect(
            await screen.findByText('За столом «Зварювання 1» працюють лише: Зварник.'),
        ).toBeInTheDocument();
    });

    it('asks before releasing a table, and releases it by code', async () => {
        vi.mocked(productionApi.releaseTable).mockResolvedValue({
            released: true,
            workplace: WELD,
        });
        renderPanel(true);
        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));

        await userEvent.click(await screen.findByRole('button', { name: 'Звільнити стіл weld_1' }));

        const question = await screen.findByRole('dialog', {
            name: 'Звільнити стіл «Зварювання 1»?',
        });
        expect(question).toHaveTextContent('Коваль Марія більше не за цим столом');
        expect(productionApi.releaseTable).not.toHaveBeenCalled();

        await userEvent.click(within(question).getByRole('button', { name: 'Звільнити стіл' }));

        await waitFor(() => expect(productionApi.releaseTable).toHaveBeenCalledWith('weld_1'));
        expect(
            await screen.findByText('Стіл «Зварювання 1» звільнено: Коваль Марія.'),
        ).toBeInTheDocument();
    });

    it('offers neither to a table that is switched off', async () => {
        vi.mocked(productionApi.getWorkplaces).mockResolvedValue([
            { ...WELD, is_active: false, binding: null, printer_id: null, printer_label: null },
        ]);
        renderPanel(true);
        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));
        await screen.findByText('Зварювання 1');

        expect(
            screen.queryByRole('button', { name: 'Посадити за стіл weld_1' }),
        ).not.toBeInTheDocument();
        expect(
            screen.queryByRole('button', { name: 'Звільнити стіл weld_1' }),
        ).not.toBeInTheDocument();
    });
});

describe('WorkplacesCard, the idle threshold', () => {
    it('starts from the stored value and saves a new one', async () => {
        vi.mocked(productionApi.getSettings).mockResolvedValue({
            current_battery: null,
            idle_after_minutes: 120,
        });
        vi.mocked(productionApi.setIdleThreshold).mockResolvedValue({
            current_battery: null,
            idle_after_minutes: 45,
        });
        renderPanel(true);
        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));

        const field = await screen.findByLabelText('Поріг простою, хв');
        await waitFor(() => expect(field).toHaveValue(120));
        expect(screen.getByText(/Зараз: 2 год\./)).toBeInTheDocument();
        // Nothing to save until the number moves.
        expect(screen.getByRole('button', { name: 'Зберегти поріг' })).toBeDisabled();

        await userEvent.clear(field);
        await userEvent.type(field, '45');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти поріг' }));

        await waitFor(() => expect(productionApi.setIdleThreshold).toHaveBeenCalledWith(45));
        expect(await screen.findByText('Поріг простою: 45 хв.')).toBeInTheDocument();
    });

    it("shows the server's own sentence for a number out of range", async () => {
        vi.mocked(productionApi.getSettings).mockResolvedValue({
            current_battery: null,
            idle_after_minutes: 120,
        });
        vi.mocked(productionApi.setIdleThreshold).mockRejectedValue(
            new ApiError(422, {
                detail: 'Поріг простою — від 15 хвилин до 8 годин. Введіть число хвилин від 15 до 480.',
            }),
        );
        renderPanel(true);
        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));

        const field = await screen.findByLabelText('Поріг простою, хв');
        await waitFor(() => expect(field).toHaveValue(120));
        await userEvent.clear(field);
        await userEvent.type(field, '29');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти поріг' }));

        expect(
            await screen.findByText(/Поріг простою — від 15 хвилин до 8 годин/),
        ).toBeInTheDocument();
    });

    it('asks for a whole number before it asks the server', async () => {
        vi.mocked(productionApi.getSettings).mockResolvedValue({
            current_battery: null,
            idle_after_minutes: 120,
        });
        renderPanel(true);
        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));

        const field = await screen.findByLabelText('Поріг простою, хв');
        await waitFor(() => expect(field).toHaveValue(120));
        await userEvent.clear(field);
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти поріг' }));

        expect(
            await screen.findByText('Введіть ціле число хвилин від 15 до 480.'),
        ).toBeInTheDocument();
        expect(productionApi.setIdleThreshold).not.toHaveBeenCalled();
    });
});

describe('WorkplacesCard, the pick mode («У-4»)', () => {
    it('turns the assembly pick to orders only and says what changed', async () => {
        vi.mocked(productionApi.getSettings).mockResolvedValue({
            current_battery: null,
            assembly_pick_mode: 'both',
        });
        vi.mocked(productionApi.setPickMode).mockResolvedValue({
            current_battery: null,
            assembly_pick_mode: 'order',
        });
        renderPanel(true);
        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));

        const toggle = await screen.findByRole('switch', {
            name: /Друк на збиранні лише за замовленням/,
        });
        await waitFor(() => expect(toggle).toBeEnabled());
        expect(toggle).not.toBeChecked();
        await userEvent.click(toggle);

        await waitFor(() => expect(productionApi.setPickMode).toHaveBeenCalledWith('order'));
        expect(
            await screen.findByText('Столи збирання друкують лише за замовленням.'),
        ).toBeInTheDocument();
        expect(toggle).toBeChecked();
    });

    it('stays disabled against a server that does not send the mode', async () => {
        renderPanel(true);
        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));

        expect(
            await screen.findByRole('switch', { name: /Друк на збиранні лише за замовленням/ }),
        ).toBeDisabled();
    });

    it("shows the server's sentence when the switch is refused", async () => {
        vi.mocked(productionApi.getSettings).mockResolvedValue({
            current_battery: null,
            assembly_pick_mode: 'order',
        });
        vi.mocked(productionApi.setPickMode).mockRejectedValue(
            new ApiError(403, { detail: 'Режим вибору змінює бригадир або керівник.' }),
        );
        renderPanel(true);
        await userEvent.click(screen.getByRole('tab', { name: 'Столи' }));

        const toggle = await screen.findByRole('switch', {
            name: /Друк на збиранні лише за замовленням/,
        });
        await waitFor(() => expect(toggle).toBeChecked());
        await userEvent.click(toggle);

        expect(
            await screen.findByText('Режим вибору змінює бригадир або керівник.'),
        ).toBeInTheDocument();
    });
});
