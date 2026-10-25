import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { productionApi } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { UNIT_STAGE_LABELS } from '@/features/production/stageLabels';
import { useStationChannel } from '@/hooks/useStationChannel';
import ProductionPanel from './ProductionPanel';
import { DAY, emptyDashboard } from './productionFixtures';

vi.mock('@/api/production.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/production.api')>();
    return {
        ...actual,
        productionApi: { ...actual.productionApi, getDashboard: vi.fn() },
    };
});
// The socket is the hook's own test; here it only has to be asked for.
vi.mock('@/hooks/useStationChannel', () => ({ useStationChannel: vi.fn(() => false) }));

function renderPanel(onOpenScheme?: () => void) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <MemoryRouter initialEntries={['/control-panel']}>
            <QueryClientProvider client={client}>
                <ToastProvider>
                    <ConfirmProvider>{children}</ConfirmProvider>
                </ToastProvider>
            </QueryClientProvider>
        </MemoryRouter>
    );
    return render(
        <Routes>
            <Route
                path="/control-panel"
                element={
                    <ProductionPanel
                        attDate={DAY}
                        canManage={false}
                        canErase={false}
                        onOpenScheme={onOpenScheme}
                    />
                }
            />
            <Route path="/personnel" element={<p>Сторінка розподілу</p>} />
        </Routes>,
        { wrapper },
    );
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('ProductionPanel', () => {
    it('draws a stage column for every pilot stage, for the day on screen', async () => {
        vi.mocked(productionApi.getDashboard).mockResolvedValue(
            emptyDashboard({
                wip: [
                    {
                        battery_id: 3,
                        battery_name: 'ПА-48',
                        assembled: 4,
                        welded: 2,
                        soldered: 1,
                        ready: 5,
                        defect: 1,
                    },
                ],
            }),
        );
        renderPanel();

        expect(await screen.findByText('ПА-48')).toBeInTheDocument();
        for (const stage of ['welded', 'soldered', 'ready', 'defect'] as const) {
            expect(
                screen.getByRole('columnheader', {
                    name: new RegExp(`^${UNIT_STAGE_LABELS[stage]}`),
                }),
            ).toBeInTheDocument();
        }
        expect(productionApi.getDashboard).toHaveBeenCalledWith(DAY);

        // A scan anywhere moves this day's board and its reconciliation.
        const [topic, keys, enabled] = vi.mocked(useStationChannel).mock.calls.at(-1)!;
        expect(topic).toBe('production');
        expect(enabled).toBe(true);
        expect(keys).toEqual(
            expect.arrayContaining([
                productionKeys.dashboard(DAY),
                productionKeys.reconciliation(DAY),
            ]),
        );
    });

    it('says the shop has not scanned yet on an empty day, not a table of zeros', async () => {
        vi.mocked(productionApi.getDashboard).mockResolvedValue(emptyDashboard());
        renderPanel();

        expect(await screen.findByText('Цех ще не сканував за цей день')).toBeInTheDocument();
        expect(screen.queryByRole('table')).not.toBeInTheDocument();
        expect(screen.queryByText('0')).not.toBeInTheDocument();
    });

    it('offers no «Столи» tab without manage_production', async () => {
        vi.mocked(productionApi.getDashboard).mockResolvedValue(emptyDashboard());
        renderPanel();

        await waitFor(() => expect(productionApi.getDashboard).toHaveBeenCalled());
        expect(screen.getAllByRole('tab').map((tab) => tab.textContent)).toEqual([
            'Потік',
            'Люди',
            'Звірка',
            'Графіки',
        ]);
    });
});

/** «Схема залу» («Я», review): a router link, shown from rank 5, switching the section in place. */
describe('ProductionPanel and «Схема залу»', () => {
    it('is not drawn for whoever cannot open «Розподіл» (below rank 5)', async () => {
        vi.mocked(productionApi.getDashboard).mockResolvedValue(emptyDashboard({}));
        renderPanel();

        await waitFor(() => expect(productionApi.getDashboard).toHaveBeenCalled());
        expect(screen.queryByRole('link', { name: /Схема залу/ })).not.toBeInTheDocument();
    });

    it('opens «Розподіл» in «Схема» in place, with the board’s own route as its address', async () => {
        vi.mocked(productionApi.getDashboard).mockResolvedValue(emptyDashboard({}));
        const open = vi.fn();
        renderPanel(open);

        const link = await screen.findByRole('link', { name: /Схема залу/ });
        expect(link).toHaveAttribute('href', '/personnel?mode=scheme');
        fireEvent.click(link);

        expect(open).toHaveBeenCalledTimes(1);
        // No navigation, no page load: the panel stays and switches its section.
        expect(screen.queryByText('Сторінка розподілу')).not.toBeInTheDocument();
    });

    it('leaves a modified click to the browser: the board’s route through the router', async () => {
        vi.mocked(productionApi.getDashboard).mockResolvedValue(emptyDashboard({}));
        const open = vi.fn();
        renderPanel(open);

        fireEvent.click(await screen.findByRole('link', { name: /Схема залу/ }), { ctrlKey: true });

        expect(open).not.toHaveBeenCalled();
    });
});
