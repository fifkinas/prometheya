import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { directorApi } from '@/api/director.api';
import { doorApi } from '@/api/door.api';
import { personnelApi } from '@/api/personnel.api';
import { productionApi } from '@/api/production.api';

import WhoSitsWhere from './WhoSitsWhere';
import * as fx from './overviewFixtures';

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
vi.mock('@/api/director.api', async (importOriginal) => ({
    ...(await importOriginal<typeof import('@/api/director.api')>()),
    directorApi: { getActionLogs: vi.fn() },
}));

const DAY = '2026-11-06';

function renderHall(props: Partial<React.ComponentProps<typeof WhoSitsWhere>> = {}) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
        <QueryClientProvider client={client}>
            <WhoSitsWhere
                workers={fx.staff()}
                canViewProduction
                rank={6}
                canViewActionLogs
                {...props}
            />
        </QueryClientProvider>,
    );
}

beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-11-06T10:40:00Z'));
    vi.mocked(productionApi.getHall).mockResolvedValue(fx.hall());
    vi.mocked(productionApi.getWorkplaces).mockResolvedValue(fx.workplaces(DAY));
    vi.mocked(personnelApi.getBoard).mockResolvedValue(fx.board(DAY));
    vi.mocked(doorApi.getDay).mockResolvedValue(fx.doorDay(DAY));
    vi.mocked(directorApi.getActionLogs).mockResolvedValue(fx.actionLogs(DAY));
});

afterEach(() => {
    vi.useRealTimers();
    vi.clearAllMocks();
});

describe('WhoSitsWhere', () => {
    it('says the three counts with one planned-but-empty table per zone', async () => {
        renderHall();
        const figures = await screen.findByTestId('hall-figures');
        expect(figures).toHaveTextContent('14сидять');
        expect(figures).toHaveTextContent('5вільних');
        expect(
            await within(screen.getByTestId('hall-figures')).findByText(/очікуються/),
        ).toHaveTextContent('3очікуються');
        const welding = screen.getByRole('region', { name: 'Зварка: сидять 4 з 6' });
        expect(within(welding).getByText('чекаємо')).toBeInTheDocument();
        expect(within(welding).getByText('Зварка 1_3')).toBeInTheDocument();
    });

    it('splits the expected by the door, with the time of the pass', async () => {
        renderHall();
        const card = await screen.findByRole('region', { name: 'Очікуються, ще не сіли' });
        expect(await within(card).findByText('Пройшли прохідну · 2')).toBeInTheDocument();
        expect(within(card).getByText('Не приходили · 1')).toBeInTheDocument();
        expect(within(card).getByText('07:58')).toBeInTheDocument();
    });

    it('says «Прохідна не підключена» when the door is silent today', async () => {
        vi.mocked(doorApi.getDay).mockResolvedValue(fx.doorDayEmpty(DAY));
        renderHall();
        expect(await screen.findByText('Прохідна не підключена')).toBeInTheDocument();
        expect(screen.queryByText(/Не приходили/)).not.toBeInTheDocument();
    });

    it('draws «Останні події» with the journal link only with view_action_logs', async () => {
        const onOpenJournal = vi.fn();
        renderHall({ onOpenJournal });
        expect(await screen.findByRole('region', { name: 'Останні події' })).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Журнал' }));
        expect(onOpenJournal).toHaveBeenCalledOnce();
    });

    it('leaves the events out without view_action_logs, and never reads the journal', async () => {
        renderHall({ canViewActionLogs: false });
        await screen.findByTestId('hall-figures');
        expect(screen.queryByRole('region', { name: 'Останні події' })).not.toBeInTheDocument();
        expect(directorApi.getActionLogs).not.toHaveBeenCalled();
    });

    it('opens a person from a seat when the panel gives a way, and not otherwise', async () => {
        const onPersonClick = vi.fn();
        renderHall({ onPersonClick });
        await userEvent.click(
            await screen.findByRole('button', {
                name: /^Відкрити картку: .*за столом «Збірка 1_0»$/,
            }),
        );
        expect(onPersonClick).toHaveBeenCalledOnce();
    });

    it('draws a masked sitter at his table, with no card to open («Ж-15c»)', async () => {
        vi.mocked(productionApi.getWorkplaces).mockResolvedValue(
            fx.workplaces(DAY).map((table) =>
                table.label_uk === 'Збірка 1_0' && table.binding
                    ? {
                          ...table,
                          binding: { ...table.binding, worker_id: null, full_name: 'приховано' },
                      }
                    : table,
            ),
        );
        const onPersonClick = vi.fn();
        renderHall({ onPersonClick });

        expect(await screen.findByTestId('hall-figures')).toHaveTextContent('14сидять');
        expect(await screen.findByText('приховано')).toBeInTheDocument();
        expect(
            screen.queryByRole('button', {
                name: /^Відкрити картку: .*за столом «Збірка 1_0»$/,
            }),
        ).toBeNull();
    });

    it('draws seats as plain text without a way to open a person', async () => {
        renderHall();
        await screen.findByTestId('hall-figures');
        expect(screen.queryByRole('button', { name: /^Відкрити картку/ })).not.toBeInTheDocument();
    });

    it('says the hall is not drawn when the plan is empty', async () => {
        vi.mocked(productionApi.getHall).mockResolvedValue({ ...fx.hall(), items: [] });
        renderHall();
        expect(
            await screen.findByText('Зал не намальований - відкрийте конструктор залу.'),
        ).toBeInTheDocument();
    });

    it('does not say who is expected without the rank that reads the plan', async () => {
        renderHall({ rank: 4 });
        const figures = await screen.findByTestId('hall-figures');
        expect(figures).not.toHaveTextContent('очікуються');
        expect(personnelApi.getBoard).not.toHaveBeenCalled();
        expect(doorApi.getDay).not.toHaveBeenCalled();
    });
});

describe('WhoSitsWhere with answers missing their lists', () => {
    it('draws the tab, not a crash, when the tables and the door day come back without lists', async () => {
        vi.mocked(productionApi.getWorkplaces).mockResolvedValue(
            {} as unknown as ReturnType<typeof fx.workplaces>,
        );
        vi.mocked(doorApi.getDay).mockResolvedValue({ status: 'success' } as unknown as ReturnType<
            typeof fx.doorDay
        >);
        vi.mocked(directorApi.getActionLogs).mockResolvedValue(
            {} as unknown as ReturnType<typeof fx.actionLogs>,
        );
        renderHall();
        const figures = await screen.findByTestId('hall-figures');
        expect(figures).toHaveTextContent('0сидять');
    });
});
