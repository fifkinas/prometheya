import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { changesApi } from '@/api/changes.api';
import { doorApi } from '@/api/door.api';
import { foremanApi } from '@/api/foreman.api';
import { ordersApi } from '@/api/orders.api';
import { personnelApi } from '@/api/personnel.api';
import { productionApi } from '@/api/production.api';
import { overviewApi } from '@/api/overview.api';
import type { DashboardData } from '@/features/control-panel/sections/useDirectorData';
import { sentence } from '@/test/text';

import OverviewToday from './OverviewToday';
import * as fx from './overviewFixtures';

vi.mock('@/api/overview.api', async (importOriginal) => ({
    ...(await importOriginal<typeof import('@/api/overview.api')>()),
    overviewApi: { getProductionToday: vi.fn(), getQualityToday: vi.fn() },
}));
vi.mock('@/api/orders.api', async (importOriginal) => ({
    ...(await importOriginal<typeof import('@/api/orders.api')>()),
    ordersApi: { list: vi.fn() },
}));
vi.mock('@/api/changes.api', async (importOriginal) => ({
    ...(await importOriginal<typeof import('@/api/changes.api')>()),
    changesApi: { list: vi.fn() },
}));
vi.mock('@/api/production.api', async (importOriginal) => ({
    ...(await importOriginal<typeof import('@/api/production.api')>()),
    productionApi: { getHall: vi.fn(), getWorkplaces: vi.fn() },
}));
vi.mock('@/api/personnel.api', async (importOriginal) => ({
    ...(await importOriginal<typeof import('@/api/personnel.api')>()),
    personnelApi: { getBoard: vi.fn() },
}));
vi.mock('@/api/door.api', async (importOriginal) => ({
    ...(await importOriginal<typeof import('@/api/door.api')>()),
    doorApi: { getDay: vi.fn() },
}));
vi.mock('@/api/foreman.api', async (importOriginal) => ({
    ...(await importOriginal<typeof import('@/api/foreman.api')>()),
    foremanApi: { checkSession: vi.fn() },
}));

const DAY = '2026-11-06';

const data = (): DashboardData => ({
    liveShifts: fx.liveShifts(),
    analytics: null,
    liveAttendance: fx.liveAttendance(DAY),
    workers: fx.staff(),
    phasesData: [],
    materials: [],
    specs: [],
});

function session(permissions: string[]) {
    vi.mocked(foremanApi.checkSession).mockResolvedValue({
        status: 'success',
        permissions,
    });
}

function renderOverview(props: Partial<React.ComponentProps<typeof OverviewToday>> = {}) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const handlers = { onOpenTimesheet: vi.fn(), onOpenHall: vi.fn() };
    render(
        <QueryClientProvider client={client}>
            <OverviewToday
                data={data()}
                viewerCode={null}
                canViewProduction
                rank={6}
                {...handlers}
                {...props}
            />
        </QueryClientProvider>,
    );
    return handlers;
}

beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-11-06T10:40:00Z'));
    vi.mocked(overviewApi.getProductionToday).mockResolvedValue(fx.productionToday());
    vi.mocked(overviewApi.getQualityToday).mockResolvedValue(fx.qualityToday());
    vi.mocked(ordersApi.list).mockResolvedValue(fx.orders());
    vi.mocked(changesApi.list).mockResolvedValue(fx.changes());
    vi.mocked(productionApi.getHall).mockResolvedValue(fx.hall());
    vi.mocked(productionApi.getWorkplaces).mockResolvedValue(fx.workplaces(DAY));
    vi.mocked(personnelApi.getBoard).mockResolvedValue(fx.board(DAY));
    vi.mocked(doorApi.getDay).mockResolvedValue(fx.doorDay(DAY));
});

afterEach(() => {
    vi.useRealTimers();
    vi.clearAllMocks();
});

describe('OverviewToday', () => {
    it('draws every card from its read', async () => {
        session(['manage_orders', 'view_production']);
        renderOverview();
        expect(await screen.findByText('214')).toBeInTheDocument();
        expect(await screen.findByText('1,8 %')).toBeInTheDocument();
        // The order number is its own `OrderNo`, so the row is read whole.
        expect((await screen.findByText(sentence('№ 418'))).parentElement).toHaveTextContent(
            '№ 418 · ФОП Гнатюк',
        );
        expect(screen.getByRole('region', { name: 'Зміни бригадирів' })).toBeInTheDocument();
        expect(screen.getByRole('region', { name: 'Люди сьогодні' })).toBeInTheDocument();
        expect(screen.getByRole('region', { name: 'Нововведення' })).toBeInTheDocument();
        await waitFor(() =>
            expect(screen.getByTestId('hall-line')).toHaveTextContent('Зал: сидять 14'),
        );
    });

    it('draws no «Замовлення в роботі» without manage_orders, and never asks for them', async () => {
        session(['view_production']);
        renderOverview();
        expect(await screen.findByText('214')).toBeInTheDocument();
        expect(
            screen.queryByRole('region', { name: 'Замовлення в роботі' }),
        ).not.toBeInTheDocument();
        expect(ordersApi.list).not.toHaveBeenCalled();
    });

    it('leaves the hall out for a reader without view_production', async () => {
        session([]);
        renderOverview({ canViewProduction: false });
        expect(await screen.findByText('214')).toBeInTheDocument();
        expect(screen.queryByTestId('hall-line')).not.toBeInTheDocument();
        expect(productionApi.getWorkplaces).not.toHaveBeenCalled();
    });

    it('opens the timesheet and the hall tab from its links', async () => {
        session(['view_production']);
        const handlers = renderOverview();
        await userEvent.click(await screen.findByRole('button', { name: 'Табель' }));
        await userEvent.click(screen.getByRole('button', { name: 'Хто де сидить' }));
        expect(handlers.onOpenTimesheet).toHaveBeenCalledOnce();
        expect(handlers.onOpenHall).toHaveBeenCalledOnce();
    });
});

describe('OverviewToday with a door day missing its rows', () => {
    it('keeps the panel up: the crash «Системний збій» came from this answer', async () => {
        session(['view_production']);
        vi.mocked(doorApi.getDay).mockResolvedValue({ status: 'success' } as unknown as ReturnType<
            typeof fx.doorDay
        >);
        vi.mocked(ordersApi.list).mockResolvedValue({} as unknown as ReturnType<typeof fx.orders>);
        renderOverview();
        expect(await screen.findByText('214')).toBeInTheDocument();
        await waitFor(() =>
            expect(screen.getByTestId('hall-line')).toHaveTextContent('Зал: сидять 14'),
        );
    });
});
