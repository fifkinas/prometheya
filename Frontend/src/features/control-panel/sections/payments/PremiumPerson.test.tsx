import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import PremiumPerson from './PremiumPerson';
import { premiumApi, type PremiumPerson as Person, type PremiumReceipt } from '@/api/premium.api';
import { ApiError } from '@/api/client';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { daysBeforeISO, todayKyivISO } from '@/lib/date';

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

// The queries normalise whitespace, so the money's hard spaces read as plain
// ones here; the bytes themselves are pinned in premiumWords.test.ts.
const NBSP = ' ';

const receipt = (over: Partial<PremiumReceipt> = {}): PremiumReceipt => ({
    id: 40,
    worker_id: 7,
    full_name: null,
    date_from: '2026-10-25',
    date_to: '2026-10-31',
    span: '25–31.10',
    base_amount: '300.00',
    coefficient: '1.30',
    amount: '390.00',
    percent: '120.0',
    days_count: 1,
    paid_at: '2026-11-01T18:00:00+02:00',
    paid_by: 'Директор Тест',
    voided_at: null,
    voided_by: null,
    void_reason: null,
    note: null,
    live: true,
    ...over,
});

const person = (
    period: Partial<Person['period']> = {},
    receipts: PremiumReceipt[] = [],
): Person => ({
    worker: {
        worker_id: 7,
        full_name: 'Іваненко Петро',
        specialization: 'welder',
        post_label: 'Зварник',
        spec_order: 10,
        is_archived: false,
        own_hours_locked: false,
    },
    settings: {
        coefficient: '1.30',
        threshold: 105,
        premium_from: '2026-10-01',
        enabled: true,
        off_text: null,
    },
    period: {
        start: '2026-11-01',
        end: '2026-11-07',
        enabled: true,
        coefficient: '1.30',
        threshold: 105,
        counted_days: 1,
        waiting_days: 0,
        percent: '108.4',
        base: '1240.00',
        amount: '1612.00',
        payable: true,
        reason: null,
        span: '01–07.11',
        days: [
            {
                date: '2026-11-03',
                kind: 'counted',
                note: null,
                percent: '120.0',
                debit_percent: null,
                hours: '10.00',
                rate: '150.00',
                delta: '300.00',
            },
        ],
        ...period,
    },
    receipts,
});

function renderPerson() {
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
    return render(<PremiumPerson workerId={7} />, { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('one person’s premium', () => {
    it('writes the footer from the API strings and names the sum on the button', async () => {
        vi.mocked(premiumApi.getPerson).mockResolvedValue(person());
        renderPerson();

        expect(
            await screen.findByText(
                `Період 01–07.11: 108,4 % · база +1${NBSP}240${NBSP}₴ · × 1,30 = 1${NBSP}612${NBSP}₴`,
            ),
        ).toBeInTheDocument();
        expect(screen.getByText(`+300${NBSP}₴`)).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /^Виплатити премію 1\s612\s₴$/ })).toBeEnabled();
    });

    it('pays the period through yesterday at the amount the page showed', async () => {
        vi.mocked(premiumApi.getPerson).mockResolvedValue(person());
        vi.mocked(premiumApi.pay).mockResolvedValue(
            receipt({ id: 41, span: '01–07.11', amount: '1612.00', days_count: 5 }),
        );
        renderPerson();

        await userEvent.click(
            await screen.findByRole('button', { name: /^Виплатити премію 1\s612\s₴$/ }),
        );
        await userEvent.click(await screen.findByRole('button', { name: 'Виплатити' }));

        await waitFor(() =>
            expect(premiumApi.pay).toHaveBeenCalledWith(
                7,
                daysBeforeISO(todayKyivISO(), 1),
                '1612.00',
            ),
        );
    });

    it('disables the button and says the server’s reason', async () => {
        const reason = 'Явку не відмічено за 2 дні — премія чекає (05.11, 06.11)';
        vi.mocked(premiumApi.getPerson).mockResolvedValue(
            person({ payable: false, reason, waiting_days: 2 }),
        );
        renderPerson();

        expect(await screen.findByTestId('premium-reason')).toHaveTextContent(reason);
        expect(screen.getByRole('button', { name: 'Виплатити премію' })).toBeDisabled();
    });

    it('asks a reason through the dialog and keeps it open on a refusal', async () => {
        vi.mocked(premiumApi.getPerson).mockResolvedValue(
            person({}, [receipt(), receipt({ id: 39, span: '18–24.10', live: true })]),
        );
        vi.mocked(premiumApi.void).mockRejectedValue(
            new ApiError(409, {
                detail: 'Анулювати можна лише останню премію людини — спершу анулюйте премію за 01–07.11',
            }),
        );
        renderPerson();

        // Only the newest live receipt offers the void.
        const voids = await screen.findAllByRole('button', { name: 'Анулювати' });
        expect(voids).toHaveLength(1);
        await userEvent.click(voids[0]!);

        const dialog = await screen.findByRole('dialog');
        await userEvent.type(within(dialog).getByLabelText('Причина'), 'ab');
        await userEvent.click(within(dialog).getByRole('button', { name: 'Анулювати премію' }));
        expect(
            within(dialog).getByText('Напишіть причину анулювання — щонайменше 3 символи'),
        ).toBeInTheDocument();
        expect(premiumApi.void).not.toHaveBeenCalled();

        await userEvent.type(within(dialog).getByLabelText('Причина'), 'c не той');
        await userEvent.click(within(dialog).getByRole('button', { name: 'Анулювати премію' }));

        await waitFor(() => expect(premiumApi.void).toHaveBeenCalledWith(40, 'abc не той'));
        expect(
            await within(dialog).findByText(
                'Анулювати можна лише останню премію людини — спершу анулюйте премію за 01–07.11',
            ),
        ).toBeInTheDocument();
        expect(screen.getByRole('dialog')).toBeInTheDocument();
    });

    it('says the premium is off while «Премія діє з» is empty', async () => {
        const off = 'Премію не ввімкнено — задайте «Премія діє з»';
        vi.mocked(premiumApi.getPerson).mockResolvedValue({
            ...person({ start: null, payable: false, reason: off }),
            settings: {
                coefficient: '1.30',
                threshold: 105,
                premium_from: null,
                enabled: false,
                off_text: off,
            },
        });
        renderPerson();

        expect(await screen.findByText(off)).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Виплатити премію/ })).not.toBeInTheDocument();
    });
});
