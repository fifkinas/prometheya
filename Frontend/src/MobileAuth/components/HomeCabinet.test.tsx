/**
 * The home cabinet («СК-45», D7, D9, P-151 A1): three screens drawn by the floor
 * cabinet's own components, fed from `/home/*`, with nothing that writes.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { authApi, type MyPay } from '@/api/authService';
import { ApiError } from '@/api/client';
import { homeApi, type HomeCheck } from '@/api/home.api';
import { homeKeys } from '@/api/queryKeys';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { todayKyivISO } from '@/lib/date';
import { HomeCabinet } from './HomeCabinet';

vi.mock('@/api/authService', () => ({
    authApi: {
        getMyPay: vi.fn(),
        getMyRequests: vi.fn(),
        createRequest: vi.fn(),
        getMyProduction: vi.fn(),
        getMyScanDays: vi.fn(),
    },
}));

vi.mock('@/api/home.api', () => ({
    homeApi: {
        pay: vi.fn(),
        production: vi.fn(),
        scanDays: vi.fn(),
        profile: vi.fn(),
        requests: vi.fn(),
        logout: vi.fn(),
    },
}));

const CHECK: HomeCheck = {
    status: 'success',
    full_name: 'Тест Людина',
    specialization_label: 'Паяльщик',
    home: true,
    expires_at: '2027-02-14T09:12:00+02:00',
    days: 90,
};

const PAY: MyPay = {
    worker: { id: 7, full_name: 'Тест Людина', specialization: 'solderer', is_archived: false },
    month: '2026-11',
    days: [
        {
            date: '2026-11-03',
            hours: 8,
            spec_code: 'solderer',
            spec_label: 'Паяльщик',
            amount: 1440,
            paid: false,
            payout_id: null,
            receipt: null,
        },
    ],
    absences: [],
    unpaid: [],
    totals: { today: 0, last3: 1440, week: 1440, month: 1440 },
    debt: { days: 1, hours: 8, amount: 1440, oldest: '2026-11-03' },
};

function renderCabinet() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
    const view = render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>
                    <HomeCabinet check={CHECK} />
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>,
    );
    return { queryClient, invalidate, unmount: view.unmount };
}

describe('HomeCabinet', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(homeApi.pay).mockResolvedValue(PAY);
        vi.mocked(homeApi.production).mockReturnValue(new Promise(() => {}));
        vi.mocked(homeApi.requests).mockResolvedValue([]);
        vi.mocked(homeApi.profile).mockResolvedValue({
            full_name: 'Тест Людина',
            unique_code: '027',
            specialization: 'solderer',
            specialization_label: 'Паяльщик',
            phone: '+380501112233',
            email: null,
        });
    });

    it('has three screens and says, in A1 words, that it only reads and until when', () => {
        renderCabinet();

        const dock = screen.getByRole('tablist', { name: 'Розділи кабінету' });
        expect(
            within(dock)
                .getAllByRole('tab')
                .map((tab) => tab.textContent),
        ).toEqual(['Виплати', 'Виробіток і норма', 'Профіль']);
        expect(
            screen.getByText('Ви вдома - лише перегляд. Вхід діє до 14.02.2027.'),
        ).toBeInTheDocument();
    });

    it('draws the month from /home/pay with no ask to the office', async () => {
        renderCabinet();

        expect(await screen.findByText('Борг заводу перед вами')).toBeInTheDocument();
        expect(homeApi.pay).toHaveBeenCalled();
        expect(authApi.getMyPay).not.toHaveBeenCalled();
        expect(authApi.getMyRequests).not.toHaveBeenCalled();
        expect(screen.queryByRole('button', { name: /Попросити виплату/ })).toBeNull();
        expect(screen.queryByRole('button', { name: /Попросити підвищення/ })).toBeNull();
        expect(screen.queryByRole('button', { name: 'Оскаржити день' })).toBeNull();
        expect(screen.queryByText('Мої запити')).toBeNull();
    });

    it('reads the day of «Виробіток і норма» from /home/production', async () => {
        const user = userEvent.setup();
        renderCabinet();

        await user.click(screen.getByRole('tab', { name: 'Виробіток і норма' }));

        await waitFor(() => expect(homeApi.production).toHaveBeenCalledWith(todayKyivISO()));
        expect(authApi.getMyProduction).not.toHaveBeenCalled();
    });

    it('draws no badge, table, attendance mark or instructions', async () => {
        renderCabinet();
        await screen.findByText('Борг заводу перед вами');

        for (const name of ['Мій бейдж', 'Взяти стіл', 'Друк етикетки', 'Інструкції']) {
            expect(screen.queryByRole('button', { name })).toBeNull();
        }
    });

    it('a 401 on a read asks the session question again', async () => {
        vi.mocked(homeApi.pay).mockRejectedValue(
            new ApiError(401, { detail: 'Вхід з дому закінчився. Увійдіть ще раз.' }),
        );
        const { invalidate } = renderCabinet();

        await waitFor(() =>
            expect(invalidate).toHaveBeenCalledWith({ queryKey: homeKeys.session() }),
        );
    });

    it('leaving the cabinet forgets its reads, so the next person never sees them', async () => {
        const { queryClient, unmount } = renderCabinet();
        const session = { kind: 'none', notice: 'Вхід з дому закінчився. Увійдіть ще раз.' };
        queryClient.setQueryData(homeKeys.session(), session);

        await screen.findByText('Борг заводу перед вами');
        await waitFor(() => expect(queryClient.getQueryData(homeKeys.profile())).toBeDefined());
        const homePay = () => queryClient.getQueryCache().findAll({ queryKey: ['home', 'pay'] });
        expect(homePay()).toHaveLength(1);

        unmount();

        expect(queryClient.getQueryData(homeKeys.profile())).toBeUndefined();
        expect(homePay()).toHaveLength(0);
        // The sentence about the session that ended stays for the login door.
        expect(queryClient.getQueryData(homeKeys.session())).toEqual(session);
    });

    it('reads «Мої звернення» with a file count and says writing is done at the plant', async () => {
        const user = userEvent.setup();
        vi.mocked(homeApi.requests).mockResolvedValue([
            {
                id: 5,
                worker_id: 7,
                worker_name: 'Тест Людина',
                kind: 'bug',
                work_date: null,
                message: 'Екран столу не відповідає після сканування.',
                status: 'open',
                created_at: '2026-12-05T14:02:00+02:00',
                resolved_at: null,
                resolution_comment: null,
                seen_at: '2026-12-05T15:10:00+02:00',
                file_count: 2,
            },
            {
                id: 4,
                worker_id: 7,
                worker_name: 'Тест Людина',
                kind: 'payout',
                work_date: null,
                message: null,
                status: 'open',
                created_at: '2026-12-04T09:00:00+02:00',
                resolved_at: null,
                resolution_comment: null,
                file_count: 0,
            },
        ]);
        renderCabinet();

        await user.click(screen.getByRole('tab', { name: 'Профіль' }));

        expect(await screen.findByText('Помилка в програмі')).toBeInTheDocument();
        expect(
            screen.getByText('Написати керівництву можна із заводу: увійдіть через код на столі.'),
        ).toBeInTheDocument();
        expect(screen.getByText('2 файли - відкриваються на заводі')).toBeInTheDocument();
        expect(screen.getByText('Прочитано 05.12 о 15:10')).toBeInTheDocument();
        // The pay ask is «Виплати»'s; nothing on this card writes or opens a file.
        expect(screen.queryByText('Виплата')).toBeNull();
        expect(screen.queryByRole('button', { name: 'Написати керівництву' })).toBeNull();
        expect(authApi.createRequest).not.toHaveBeenCalled();
    });

    it('«Вийти» ends the home session and leaves for the login page', async () => {
        const user = userEvent.setup();
        vi.mocked(homeApi.logout).mockResolvedValue();
        const { queryClient } = renderCabinet();

        await user.click(screen.getByRole('tab', { name: 'Профіль' }));
        expect(await screen.findByText('+380501112233')).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Вийти' }));
        const dialog = await screen.findByRole('dialog');
        await user.click(within(dialog).getByRole('button', { name: 'Вийти' }));

        await waitFor(() => expect(homeApi.logout).toHaveBeenCalledTimes(1));
        await waitFor(() =>
            expect(queryClient.getQueryData(homeKeys.session())).toEqual({
                kind: 'none',
                notice: null,
            }),
        );
    });
});
