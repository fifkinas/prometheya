import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { directorApi, type PayRateRow, type PayRatesList } from '@/api/director.api';
import { ToastProvider } from '@/components/ui';
import SalaryRatesPanel from './SalaryRatesPanel';

vi.mock('@/api/director.api', () => ({
    directorApi: {
        getPayRates: vi.fn(),
        createPayRate: vi.fn(),
        renamePayRate: vi.fn(),
        setPayRateAmount: vi.fn(),
        withdrawPayRateAmount: vi.fn(),
        retirePayRate: vi.fn(),
        restorePayRate: vi.fn(),
        makeDefaultPayRate: vi.fn(),
    },
}));

const row = (over: Partial<PayRateRow>): PayRateRow => ({
    id: 1,
    label: 'Висока',
    amount_now: 180,
    valid_from_now: '2026-10-16',
    next: null,
    posts: [],
    people: 0,
    is_default: false,
    retired_at: null,
    ...over,
});

const LIST: PayRatesList = {
    rates: [
        row({
            id: 1,
            label: 'Висока',
            posts: [
                { code: 'solderer', label: 'Паяльник' },
                { code: 'welder', label: 'Зварник' },
            ],
            people: 6,
            next: { amount: 190, valid_from: '2026-11-01' },
        }),
        row({ id: 2, label: 'Звичайна', amount_now: 150, is_default: true, people: 9 }),
        row({ id: 3, label: 'Нічна', amount_now: 200, retired_at: '2026-10-16T10:00:00+03:00' }),
    ],
    personal: [
        {
            worker_id: 7,
            full_name: 'Іваненко Іван Іванович',
            amount: 210,
            valid_from: '2026-10-01',
        },
    ],
};

function renderPanel(onOpenPerson?: (person: { id: number; name: string }) => void) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>{children}</ToastProvider>
        </QueryClientProvider>
    );
    return render(<SalaryRatesPanel {...(onOpenPerson ? { onOpenPerson } : {})} />, { wrapper });
}

/** One rate's line: its figures and its actions. */
const rateBody = async (name: string) => {
    const cell = await screen.findByText(name);
    return within(cell.closest('li')!);
};

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(directorApi.getPayRates).mockResolvedValue(LIST);
});

describe('SalaryRatesPanel — the list «Щ»', () => {
    it('draws each live rate with its amount, date, posts, people and the default', async () => {
        renderPanel();

        const high = await rateBody('Висока');
        expect(high.getByText('180 ₴/год')).toBeInTheDocument();
        expect(high.getByText('16.10.2026')).toBeInTheDocument();
        expect(high.getByText('Паяльник, Зварник')).toBeInTheDocument();
        expect(high.getByText('6')).toBeInTheDocument();
        expect(high.getByText(/з 01\.11\.2026 — 190 ₴\/год/)).toBeInTheDocument();

        const low = await rateBody('Звичайна');
        expect(low.getByText('типова')).toBeInTheDocument();
        expect(low.queryByRole('button', { name: 'Зробити типовою' })).not.toBeInTheDocument();
    });

    it('adds a rate with its amount and date', async () => {
        vi.mocked(directorApi.createPayRate).mockResolvedValue({
            status: 'success',
            data: { id: 4, label: 'Майстер' },
        });
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: 'Додати ставку' }));
        await userEvent.type(screen.getByLabelText('Назва ставки'), 'Майстер');
        await userEvent.type(screen.getByLabelText(/^Сума/), '220');
        fireEvent.change(screen.getByLabelText('Діє з'), { target: { value: '2026-10-20' } });
        await userEvent.click(screen.getByRole('button', { name: 'Додати ставку' }));

        await waitFor(() =>
            expect(directorApi.createPayRate).toHaveBeenCalledWith('Майстер', 220, '2026-10-20'),
        );
    });

    it('changes an amount from a later date', async () => {
        vi.mocked(directorApi.setPayRateAmount).mockResolvedValue({ status: 'success' });
        renderPanel();

        const high = await rateBody('Висока');
        await userEvent.click(high.getByRole('button', { name: 'Змінити суму' }));
        await userEvent.type(screen.getByLabelText(/^Сума/), '195,50');
        fireEvent.change(screen.getByLabelText('Діє з'), { target: { value: '2026-12-01' } });
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти суму' }));

        await waitFor(() =>
            expect(directorApi.setPayRateAmount).toHaveBeenCalledWith(1, 195.5, '2026-12-01'),
        );
    });

    it('withdraws an amount that has not started', async () => {
        vi.mocked(directorApi.withdrawPayRateAmount).mockResolvedValue({ status: 'success' });
        renderPanel();

        const high = await rateBody('Висока');
        await userEvent.click(
            high.getByRole('button', { name: /^Скасувати суму 190\s₴\/год з 01\.11\.2026$/ }),
        );

        await waitFor(() =>
            expect(directorApi.withdrawPayRateAmount).toHaveBeenCalledWith(1, '2026-11-01'),
        );
    });

    it('shows the refusal to retire a rate posts are on, under its row', async () => {
        vi.mocked(directorApi.retirePayRate).mockRejectedValue(
            new Error('На цій ставці 2 посади: Паяльник, Зварник — спершу переведіть їх на іншу'),
        );
        renderPanel();

        const high = await rateBody('Висока');
        await userEvent.click(high.getByRole('button', { name: 'Списати' }));

        expect(await high.findByRole('alert')).toHaveTextContent(
            'На цій ставці 2 посади: Паяльник, Зварник — спершу переведіть їх на іншу',
        );
        expect(directorApi.retirePayRate).toHaveBeenCalledWith(1);
    });

    it('brings a retired rate back from «Списані ставки»', async () => {
        vi.mocked(directorApi.restorePayRate).mockResolvedValue({ status: 'success' });
        renderPanel();

        await userEvent.click(await screen.findByText('Списані ставки (1)'));
        await userEvent.click(screen.getByRole('button', { name: 'Повернути' }));

        await waitFor(() => expect(directorApi.restorePayRate).toHaveBeenCalledWith(3));
    });

    it('makes another rate the default', async () => {
        vi.mocked(directorApi.makeDefaultPayRate).mockResolvedValue({ status: 'success' });
        renderPanel();

        const high = await rateBody('Висока');
        await userEvent.click(high.getByRole('button', { name: 'Зробити типовою' }));

        await waitFor(() => expect(directorApi.makeDefaultPayRate).toHaveBeenCalledWith(1));
    });

    it('lists the personal rates and opens the person from the name', async () => {
        const onOpenPerson = vi.fn();
        renderPanel(onOpenPerson);

        expect(await screen.findByText('210 ₴/год з 01.10.2026')).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Іваненко Іван Іванович' }));

        expect(onOpenPerson).toHaveBeenCalledWith({ id: 7, name: 'Іваненко Іван Іванович' });
    });

    it('says nobody has a personal rate rather than drawing an empty list', async () => {
        vi.mocked(directorApi.getPayRates).mockResolvedValue({ ...LIST, personal: [] });
        renderPanel();

        expect(await screen.findByText(/Ні в кого немає особистої ставки/)).toBeInTheDocument();
    });
});
