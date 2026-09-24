import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { directorApi, type MergeSettings } from '@/api/director.api';
import { ToastProvider } from '@/components/ui';
import MergeRulesPanel from './MergeRulesPanel';

vi.mock('@/api/director.api', () => ({
    directorApi: { getMergeSettings: vi.fn(), saveMergeSettings: vi.fn() },
}));

/** The owner's rule of 20.09.2026, which the migration seeded the row with. */
const SEEDED: MergeSettings = {
    hours_rule: 'lowest',
    absence_order: ['sick', 'vacation', 'personal', 'truancy'],
};

function renderPanel() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <MergeRulesPanel />
            </ToastProvider>
        </QueryClientProvider>,
    );
}

const order = () =>
    within(screen.getByRole('list'))
        .getAllByRole('listitem')
        .map((row) => row.textContent?.replace(/^\d/, ''));

beforeEach(() => {
    vi.clearAllMocks();
});

describe('MergeRulesPanel («Р-22»)', () => {
    it('draws the saved rule: «менше» and the four reasons in the owner’s order', async () => {
        vi.mocked(directorApi.getMergeSettings).mockResolvedValue(SEEDED);
        renderPanel();

        expect(await screen.findByRole('radio', { name: 'Менше' })).toHaveAttribute(
            'aria-checked',
            'true',
        );
        expect(screen.getByText(/одна відмітка «відсутній» перекриває/)).toBeInTheDocument();
        expect(order()).toEqual(['Лікарняний', 'Відпустка', 'Відгул', 'Прогул']);
        expect(screen.getByRole('button', { name: 'Зберегти' })).toBeDisabled();
    });

    it('sends only the hours rule when only the hours rule moved', async () => {
        vi.mocked(directorApi.getMergeSettings).mockResolvedValue(SEEDED);
        vi.mocked(directorApi.saveMergeSettings).mockResolvedValue({
            ...SEEDED,
            hours_rule: 'highest',
            changed: true,
        });
        const user = userEvent.setup();
        renderPanel();

        await user.click(await screen.findByRole('radio', { name: 'Більше' }));
        expect(screen.getByText(/Будь-яка відмітка «присутній» перекриває/)).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Зберегти' }));

        expect(directorApi.saveMergeSettings).toHaveBeenCalledWith({ hours_rule: 'highest' });
        expect(await screen.findByText('Правила злиття явки збережено')).toBeInTheDocument();
    });

    it('moves a reason with its buttons and sends the whole new order', async () => {
        vi.mocked(directorApi.getMergeSettings).mockResolvedValue(SEEDED);
        vi.mocked(directorApi.saveMergeSettings).mockResolvedValue({
            ...SEEDED,
            absence_order: ['vacation', 'sick', 'personal', 'truancy'],
            changed: true,
        });
        const user = userEvent.setup();
        renderPanel();

        await user.click(await screen.findByRole('button', { name: 'Підняти «Відпустка»' }));
        expect(order()).toEqual(['Відпустка', 'Лікарняний', 'Відгул', 'Прогул']);
        await user.click(screen.getByRole('button', { name: 'Зберегти' }));

        expect(directorApi.saveMergeSettings).toHaveBeenCalledWith({
            absence_order: ['vacation', 'sick', 'personal', 'truancy'],
        });
    });

    it('cannot lift the first reason or lower the last', async () => {
        vi.mocked(directorApi.getMergeSettings).mockResolvedValue(SEEDED);
        renderPanel();

        expect(await screen.findByRole('button', { name: 'Підняти «Лікарняний»' })).toBeDisabled();
        expect(screen.getByRole('button', { name: 'Опустити «Прогул»' })).toBeDisabled();
    });

    it('moving a reason back where it was leaves nothing to save', async () => {
        vi.mocked(directorApi.getMergeSettings).mockResolvedValue(SEEDED);
        const user = userEvent.setup();
        renderPanel();

        await user.click(await screen.findByRole('button', { name: 'Опустити «Лікарняний»' }));
        expect(screen.getByRole('button', { name: 'Зберегти' })).toBeEnabled();
        await user.click(screen.getByRole('button', { name: 'Підняти «Лікарняний»' }));
        expect(screen.getByRole('button', { name: 'Зберегти' })).toBeDisabled();
    });

    it('puts the server’s refusal in the toast', async () => {
        vi.mocked(directorApi.getMergeSettings).mockResolvedValue(SEEDED);
        vi.mocked(directorApi.saveMergeSettings).mockRejectedValue(
            new Error('Порядок відсутностей має містити всі чотири причини по одному разу'),
        );
        const user = userEvent.setup();
        renderPanel();

        await user.click(await screen.findByRole('radio', { name: 'Більше' }));
        await user.click(screen.getByRole('button', { name: 'Зберегти' }));

        expect(
            await screen.findByText(
                'Порядок відсутностей має містити всі чотири причини по одному разу',
            ),
        ).toBeInTheDocument();
    });

    it('says the rule could not be read instead of drawing a default', async () => {
        vi.mocked(directorApi.getMergeSettings).mockRejectedValue(new Error('down'));
        renderPanel();

        expect(
            await screen.findByText(/Не вдалося прочитати правила злиття явки/),
        ).toBeInTheDocument();
        expect(screen.queryByRole('radiogroup')).not.toBeInTheDocument();
    });
});
