import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { foremanApi } from '@/api/foreman.api';
import { productionApi, type Workplace } from '@/api/production.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import ProductionPanel from './ProductionPanel';
import { DAY, emptyDashboard } from './productionFixtures';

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
        },
    };
});
vi.mock('@/api/foreman.api', () => ({ foremanApi: { getActiveBatteries: vi.fn() } }));
vi.mock('@/hooks/useStationChannel', () => ({ useStationChannel: vi.fn(() => false) }));

function renderPanel(canManage: boolean) {
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    return render(<ProductionPanel attDate={DAY} canManage={canManage} />, { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(productionApi.getDashboard).mockResolvedValue(emptyDashboard());
    vi.mocked(productionApi.getSettings).mockResolvedValue({ current_battery: null });
    vi.mocked(foremanApi.getActiveBatteries).mockResolvedValue([]);
    vi.mocked(productionApi.getTablePrinters).mockResolvedValue({
        printers: [
            { id: 4, label_uk: 'Принтер столу «Складання 1»', is_active: true },
            { id: 9, label_uk: 'Принтер столу «Складання 2»', is_active: false },
        ],
        fallback_label: 'Принтер цеху',
    });
    vi.mocked(productionApi.getWorkplaces).mockResolvedValue([
        {
            id: 1,
            code: 'weld_1',
            station_kind: 'welding',
            label_uk: 'Зварювання 1',
            is_active: true,
            display_order: 10,
            binding: {
                worker_id: 4,
                full_name: 'Коваль Марія',
                unique_code: '014',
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
        display_order: 9999,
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

    it('flips one table without disturbing the row being edited', async () => {
        const sold: Workplace = {
            id: 2,
            code: 'sold_1',
            station_kind: 'soldering',
            label_uk: 'Паяння 1',
            is_active: true,
            display_order: 20,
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
                display_order: 5,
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
            display_order: 5,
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
                display_order: 9,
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
