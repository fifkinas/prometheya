import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { doorApi, type WorkBreak, type WorkBreaks } from '@/api/door.api';
import { ToastProvider } from '@/components/ui';
import { breakLine } from './breakLine';
import WorkBreaksCard from './WorkBreaksCard';

vi.mock('@/api/door.api', () => ({
    doorApi: { getBreaks: vi.fn(), addBreak: vi.fn(), retireBreak: vi.fn() },
}));

const row = (over: Partial<WorkBreak>): WorkBreak => ({
    id: 1,
    name: 'Перерва',
    starts: '10:20:00',
    ends: '10:25:00',
    minutes: 5,
    days_mask: 127,
    days_label: 'щодня',
    deducted: true,
    valid_from: '2026-10-18',
    retired_on: null,
    current: true,
    ...over,
});

const LIST: WorkBreaks = {
    today: '2026-10-18',
    breaks: [
        row({ id: 2, name: 'Обід', starts: '12:00:00', ends: '12:40:00', minutes: 40 }),
        row({ id: 1 }),
        row({
            id: 3,
            name: 'Стара',
            starts: '15:00:00',
            ends: '15:10:00',
            retired_on: '2026-10-18',
            current: false,
        }),
    ],
    total_minutes: 45,
    deducted_minutes: 45,
};

function renderCard() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <WorkBreaksCard />
            </ToastProvider>
        </QueryClientProvider>,
    );
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('WorkBreaksCard («ХК-7»)', () => {
    it('says a break in one line', () => {
        expect(breakLine(row({}))).toBe('10:20–10:25 · Перерва · щодня · віднімається');
        expect(breakLine(row({ deducted: false, days_label: 'пн–пт' }))).toBe(
            '10:20–10:25 · Перерва · пн–пт · не віднімається',
        );
    });

    it('lists the current breaks by start, the total, and folds the retired ones', async () => {
        vi.mocked(doorApi.getBreaks).mockResolvedValue(LIST);
        renderCard();

        const first = await screen.findByText('10:20–10:25 · Перерва · щодня · віднімається');
        const lunch = screen.getByText('12:00–12:40 · Обід · щодня · віднімається');
        expect(
            first.compareDocumentPosition(lunch) & Node.DOCUMENT_POSITION_FOLLOWING,
        ).toBeTruthy();
        expect(
            screen.getByText('Перерв на день: 45 хв, з них віднімається 45 хв'),
        ).toBeInTheDocument();
        expect(screen.getByText('Оголошення перерв — на вкладці «Звук»')).toBeInTheDocument();

        expect(screen.queryByText(/Стара/)).not.toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Колишні перерви (1)' }));
        expect(screen.getByText(/Стара .* знято з 18\.10\.2026/)).toBeInTheDocument();
    });

    it('says the total in minutes exactly, never in hours', async () => {
        vi.mocked(doorApi.getBreaks).mockResolvedValue({
            ...LIST,
            total_minutes: 70,
            deducted_minutes: 60,
        });
        renderCard();
        expect(
            await screen.findByText('Перерв на день: 70 хв, з них віднімається 60 хв'),
        ).toBeInTheDocument();
    });

    it('retires a break from today without asking', async () => {
        vi.mocked(doorApi.getBreaks).mockResolvedValue(LIST);
        vi.mocked(doorApi.retireBreak).mockResolvedValue(LIST);
        renderCard();

        const buttons = await screen.findAllByRole('button', { name: 'Зняти з 18.10.2026' });
        await userEvent.click(buttons[0]!);
        expect(doorApi.retireBreak).toHaveBeenCalledWith(1);
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });

    it('adds a break with the chosen days and says the server’s refusal', async () => {
        vi.mocked(doorApi.getBreaks).mockResolvedValue(LIST);
        vi.mocked(doorApi.addBreak).mockRejectedValue(
            new Error('Перерва 10:20–10:25 перетинається з «Перерва»'),
        );
        renderCard();

        const add = await screen.findByRole('button', { name: 'Додати з 18.10.2026' });
        expect(add).toBeDisabled();
        expect(screen.getByText('Вкажіть назву перерви')).toBeInTheDocument();

        await userEvent.type(screen.getByLabelText('Назва'), 'Чай');
        await userEvent.type(screen.getByLabelText('З'), '14:00');
        await userEvent.type(screen.getByLabelText('До'), '14:10');
        // Saturday and Sunday off: Monday-to-Friday is the mask 31.
        await userEvent.click(screen.getByRole('button', { name: 'сб' }));
        await userEvent.click(screen.getByRole('button', { name: 'нд' }));
        await userEvent.click(screen.getByRole('switch', { name: /Віднімається/ }));
        await userEvent.click(add);

        expect(doorApi.addBreak).toHaveBeenCalledWith({
            name: 'Чай',
            starts: '14:00',
            ends: '14:10',
            days_mask: 31,
            deducted: false,
        });
        expect(
            await screen.findByText('Перерва 10:20–10:25 перетинається з «Перерва»'),
        ).toBeInTheDocument();
        // The refused break stays in the form, not cleared as if it were saved.
        expect(screen.getByLabelText('Назва')).toHaveValue('Чай');
    });

    it('says the server did not answer', async () => {
        vi.mocked(doorApi.getBreaks).mockRejectedValue(new Error('network'));
        renderCard();
        expect(await screen.findByText(/Не вдалося прочитати перерви заводу/)).toBeInTheDocument();
    });
});
