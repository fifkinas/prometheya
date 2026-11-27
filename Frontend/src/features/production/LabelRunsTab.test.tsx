import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { productionApi, type LabelRunRow } from '@/api/production.api';
import LabelRunsTab from './LabelRunsTab';
import { makeLabelRun } from './labelRunFixtures';

/**
 * «Запуски друку» («ДР-2»): the day's unit runs on the panel, a state each,
 * and the opened run label by label. Read-only: its actions are «ДР-4».
 */

function row(over: Partial<LabelRunRow>): LabelRunRow {
    return {
        run_id: 1,
        state: 'done',
        created_at: '2026-11-27T08:31:00+02:00',
        workplace_code: 'a1_1',
        workplace_label: 'Збирання 1_1',
        printer_label: 'Принтер столу a1_1',
        battery_id: 9,
        battery_name: 'PRO-3S6P-21700-50S-01',
        order_id: 41,
        requested: 10,
        printed: 10,
        sent: 0,
        uncertain: 0,
        owed: 0,
        dropped: 0,
        confirm_mode: 'ack',
        ...over,
    };
}

function renderTab() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <LabelRunsTab />
        </QueryClientProvider>,
    );
}

describe('LabelRunsTab', () => {
    beforeEach(() => {
        vi.restoreAllMocks();
    });

    it('lists the day’s runs with a state each, the stopped one first as the server orders it', async () => {
        vi.spyOn(productionApi, 'getLabelRuns').mockResolvedValue([
            row({ run_id: 3, state: 'stopped', printed: 37, requested: 100, uncertain: 1 }),
            row({ run_id: 2, state: 'printing', printed: 12, requested: 40 }),
            row({ run_id: 1, state: 'closed', printed: 22, requested: 40, dropped: 18 }),
            row({
                run_id: 4,
                state: 'done',
                printed: 0,
                sent: 18,
                requested: 18,
                confirm_mode: null,
            }),
        ]);
        renderTab();

        const rows = (await screen.findAllByRole('row')).slice(1);
        expect(rows.map((r) => within(r).getAllByRole('cell').at(-1)?.textContent)).toEqual([
            'Зупинився',
            'Друкується',
            'Закрито · 18 не надруковано',
            'Готово',
        ]);
        expect(within(rows[0]!).getByText('37 із 100')).toBeInTheDocument();
        // The server's own printers answer nothing: «sent» is what they did.
        expect(within(rows[3]!).getByText('18 із 18')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Продовжити/ })).not.toBeInTheDocument();
    });

    it('opens a run with its cause, its counts and every label, without actions', async () => {
        vi.spyOn(productionApi, 'getLabelRuns').mockResolvedValue([
            row({ run_id: 501, state: 'stopped', printed: 1, requested: 3, uncertain: 1, owed: 1 }),
        ]);
        const opened = vi.spyOn(productionApi, 'getPanelLabelRun').mockResolvedValue(
            makeLabelRun(['printed', 'unconfirmed', 'queued'], {
                state: 'stopped',
                stop_detail: 'Принтер столу a1_1 повідомляє про папір або кришку.',
            }),
        );
        const user = userEvent.setup();
        renderTab();

        await user.click(await screen.findByRole('button', { name: /Відкрити запуск/ }));

        expect(opened).toHaveBeenCalledWith(501);
        expect(
            await screen.findByRole('heading', { name: /^Друк зупинився на №\s6232$/ }),
        ).toBeInTheDocument();
        expect(
            screen.getByText('Принтер столу a1_1 повідомляє про папір або кришку.'),
        ).toBeInTheDocument();
        expect(screen.getByText('невідомо')).toBeInTheDocument();
        expect(screen.getByText('не надіслано')).toBeInTheDocument();
        expect(screen.getByText('надруковано')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Продовжити|Не друкувати/ })).toBeNull();
    });
});
