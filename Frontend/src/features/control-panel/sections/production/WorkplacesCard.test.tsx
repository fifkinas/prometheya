import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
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
            { ...sold, binding: null },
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
