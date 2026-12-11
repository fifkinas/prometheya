import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import PremiumPanel from './PremiumPanel';
import { COEFFICIENT_INVALID, THRESHOLD_INVALID } from './premiumWords';
import { premiumApi, type PremiumPeople, type PremiumPersonRow } from '@/api/premium.api';
import { ApiError } from '@/api/client';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

vi.mock('@/api/premium.api', async (importOriginal) => ({
    ...(await importOriginal<typeof import('@/api/premium.api')>()),
    premiumApi: {
        getPeople: vi.fn(),
        getPerson: vi.fn(),
        putSettings: vi.fn(),
        pay: vi.fn(),
        void: vi.fn(),
    },
}));

const OFF_TEXT = 'Премію не ввімкнено — задайте «Премія діє з»';

const settings = (over: Partial<PremiumPeople['settings']> = {}): PremiumPeople['settings'] => ({
    coefficient: '1.30',
    threshold: 105,
    premium_from: '2026-11-01',
    enabled: true,
    off_text: null,
    ...over,
});

const row = (over: Partial<PremiumPersonRow>): PremiumPersonRow => ({
    worker_id: 1,
    full_name: 'Андрієнко Олег',
    specialization: 'welder',
    post_label: 'Зварник',
    spec_order: 20,
    is_archived: false,
    start: '2026-11-01',
    end: '2026-11-07',
    enabled: true,
    coefficient: '1.30',
    threshold: 105,
    counted_days: 5,
    waiting_days: 0,
    percent: '108.4',
    base: '1240.00',
    amount: '1612.00',
    payable: true,
    reason: null,
    span: '01–07.11',
    last_receipt: null,
    ...over,
});

function renderPanel(canEditSettings = true) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    return render(<PremiumPanel canEditSettings={canEditSettings} />, { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('«Оплати → Премії»', () => {
    it('lists people by post, then surname, then id — never by the money', async () => {
        vi.mocked(premiumApi.getPeople).mockResolvedValue({
            end: '2026-11-07',
            settings: settings(),
            people: [
                row({
                    worker_id: 3,
                    full_name: 'Яременко Іван',
                    spec_order: 10,
                    amount: '9000.00',
                }),
                row({ worker_id: 2, full_name: 'Іваненко Петро', spec_order: 10, amount: '1.00' }),
                row({ worker_id: 1, full_name: 'Андрієнко Олег', spec_order: 20 }),
            ],
        });
        renderPanel();

        const rows = await screen.findAllByTestId('premium-row');
        // «Іваненко» before «Яременко»: the 'uk' collation, not code points.
        expect(rows.map((r) => r.querySelector('button')?.getAttribute('aria-label'))).toEqual([
            'Премія: Іваненко Петро',
            'Премія: Яременко Іван',
            'Премія: Андрієнко Олег',
        ]);
    });

    it('says the premium is off, and lists nobody, while «Премія діє з» is empty', async () => {
        vi.mocked(premiumApi.getPeople).mockResolvedValue({
            end: '2026-11-07',
            settings: settings({ premium_from: null, enabled: false, off_text: OFF_TEXT }),
            people: [],
        });
        renderPanel();

        expect(await screen.findByTestId('premium-off')).toHaveTextContent(OFF_TEXT);
        expect(screen.queryByTestId('premium-row')).not.toBeInTheDocument();
    });

    it('says the coefficient and the threshold sentences before it asks', async () => {
        vi.mocked(premiumApi.getPeople).mockResolvedValue({
            end: '2026-11-07',
            settings: settings(),
            people: [],
        });
        renderPanel();

        const coefficient = await screen.findByLabelText('Коефіцієнт премії');
        await userEvent.clear(coefficient);
        await userEvent.type(coefficient, '0,9');
        expect(screen.getByText(COEFFICIENT_INVALID)).toBeInTheDocument();

        const threshold = screen.getByLabelText('Премія від, % норми');
        await userEvent.clear(threshold);
        await userEvent.type(threshold, '99');
        expect(screen.getByText(THRESHOLD_INVALID)).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Зберегти налаштування премії' })).toBeDisabled();
        expect(premiumApi.putSettings).not.toHaveBeenCalled();
    });

    it('saves the three numbers and shows the server refusal by its words', async () => {
        vi.mocked(premiumApi.getPeople).mockResolvedValue({
            end: '2026-11-07',
            settings: settings(),
            people: [],
        });
        vi.mocked(premiumApi.putSettings).mockRejectedValue(
            new ApiError(422, { detail: 'Коефіцієнт премії — від 1,00 до 3,00' }),
        );
        renderPanel();

        const coefficient = await screen.findByLabelText('Коефіцієнт премії');
        await userEvent.clear(coefficient);
        await userEvent.type(coefficient, '1,5');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти налаштування премії' }));

        await waitFor(() =>
            expect(premiumApi.putSettings).toHaveBeenCalledWith({
                coefficient: '1.50',
                threshold: 105,
                premium_from: '2026-11-01',
            }),
        );
        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Коефіцієнт премії — від 1,00 до 3,00',
        );
    });
});

/**
 * «БХ-2a»: the three numbers are `manage_pay_rates`; the accountant holds
 * `export_salary` without it. She sees the settings she pays by, disabled,
 * with the reason; the list of people stays as it is.
 */
describe('«Оплати → Премії» without the right to change the rules', () => {
    const REASON = 'Змінювати ставки може той, хто має право «Ставки та правила оплати»';

    it('draws the three fields and the button disabled, with the reason', async () => {
        vi.mocked(premiumApi.getPeople).mockResolvedValue({
            end: '2026-11-07',
            settings: settings(),
            people: [row({})],
        });
        renderPanel(false);

        expect(await screen.findByLabelText('Коефіцієнт премії')).toBeDisabled();
        expect(screen.getByLabelText('Премія від, % норми')).toBeDisabled();
        expect(screen.getByLabelText('Премія діє з')).toBeDisabled();
        expect(screen.getByRole('button', { name: 'Зберегти налаштування премії' })).toBeDisabled();
        expect(screen.getByText(REASON)).toBeInTheDocument();
        expect(screen.getByTestId('premium-row')).toBeInTheDocument();
        expect(premiumApi.putSettings).not.toHaveBeenCalled();
    });

    it('draws them live, with no reason, for whoever holds it', async () => {
        vi.mocked(premiumApi.getPeople).mockResolvedValue({
            end: '2026-11-07',
            settings: settings(),
            people: [],
        });
        renderPanel();

        expect(await screen.findByLabelText('Коефіцієнт премії')).toBeEnabled();
        expect(screen.queryByText(REASON)).toBeNull();
    });
});
