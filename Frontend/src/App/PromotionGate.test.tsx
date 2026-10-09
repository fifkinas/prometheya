import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { authApi } from '@/api/authService';
import { ApiError, announcePromotionPending } from '@/api/client';
import { foremanApi } from '@/api/foreman.api';
import { TELEGRAM_BOT_URL } from '@/features/auth/telegram';

import { CONFIRM_DENIED, CONFIRM_POLL_MS, PromotionGate, TELEGRAM_POLL_MS } from './PromotionGate';

vi.mock('@/api/authService', () => ({
    authApi: { setPromotionPassword: vi.fn(), getPromotion: vi.fn(), logout: vi.fn() },
}));
vi.mock('@/api/foreman.api', () => ({
    foremanApi: { getAuthStatus: vi.fn() },
}));

const PASSWORD = 'новий-пароль-1';

function Where() {
    return <span data-testid="where">{useLocation().pathname}</span>;
}

function renderGate(route = '/cabinet') {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={queryClient}>
            <MemoryRouter initialEntries={[route]}>
                <PromotionGate />
                <Where />
            </MemoryRouter>
        </QueryClientProvider>,
    );
}

function promoted(over: Partial<{ step: 'password' | 'telegram'; reset: boolean }> = {}) {
    act(() =>
        announcePromotionPending({
            step: over.step ?? 'password',
            post: 'Старший зварник',
            reset: over.reset ?? false,
        }),
    );
}

async function typePassword(user: ReturnType<typeof userEvent.setup>, repeat = PASSWORD) {
    await user.type(screen.getByLabelText('Новий пароль'), PASSWORD);
    await user.type(screen.getByLabelText('Новий пароль ще раз'), repeat);
    await user.click(screen.getByRole('button', { name: 'Зберегти пароль' }));
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.useFakeTimers({ shouldAdvanceTime: true });
});

afterEach(() => {
    vi.useRealTimers();
});

/**
 * «Х-4» (08.10.2026): a promotion into a password post no longer signs the
 * person out. The phone they were signed in on is held to this screen until the
 * password and the Telegram bot are in place.
 */
describe('PromotionGate', () => {
    it('stays out of sight until the server says a promotion is pending', () => {
        renderGate();

        expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    });

    it('names the post and the first of the two steps', () => {
        renderGate();
        promoted();

        expect(screen.getByRole('alertdialog')).toBeInTheDocument();
        expect(screen.getByText('Вас підвищено до «Старший зварник»')).toBeInTheDocument();
        expect(screen.getByText('Крок 1 з 2 — пароль')).toBeInTheDocument();
    });

    it('says a reset, not a promotion, when the password was taken away', () => {
        renderGate();
        promoted({ reset: true });

        expect(screen.getByText('Пароль скинуто')).toBeInTheDocument();
    });

    it('refuses two passwords that differ before asking the server', async () => {
        const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
        renderGate();
        promoted();

        await typePassword(user, `${PASSWORD}x`);

        expect(screen.getByRole('alert')).toHaveTextContent('Паролі не збігаються.');
        expect(authApi.setPromotionPassword).not.toHaveBeenCalled();
    });

    it('moves to the bot after the password and opens the post once the bot answers', async () => {
        vi.mocked(authApi.setPromotionPassword).mockResolvedValue({
            status: 'success',
            ended: 1,
            step: 'telegram',
            post: 'Старший зварник',
            reset: false,
        });
        vi.mocked(authApi.getPromotion)
            .mockResolvedValueOnce({
                status: 'success',
                step: 'telegram',
                post: 'Старший зварник',
                reset: false,
            })
            .mockResolvedValue({
                status: 'success',
                step: null,
                post: 'Старший зварник',
                reset: false,
            });
        const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
        renderGate();
        promoted();

        await typePassword(user);

        expect(authApi.setPromotionPassword).toHaveBeenCalledWith(PASSWORD);
        expect(await screen.findByText('Крок 2 з 2 — Telegram-бот')).toBeInTheDocument();
        expect(screen.getByRole('link', { name: 'Відкрити Telegram-бота' })).toHaveAttribute(
            'href',
            TELEGRAM_BOT_URL,
        );

        await act(() => vi.advanceTimersByTimeAsync(TELEGRAM_POLL_MS));
        expect(screen.getByRole('alertdialog')).toBeInTheDocument();

        await act(() => vi.advanceTimersByTimeAsync(TELEGRAM_POLL_MS));
        expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
        expect(screen.getByTestId('where')).toHaveTextContent(/^\/$/);
    });

    it('waits for the chat button when a chat was already bound', async () => {
        vi.mocked(authApi.setPromotionPassword).mockResolvedValue({
            status: 'success',
            ended: 2,
            step: 'confirm',
            post: 'Старший зварник',
            reset: false,
            poll_token: 'poll-1',
        });
        vi.mocked(foremanApi.getAuthStatus)
            .mockResolvedValueOnce({ status: 'pending' })
            .mockResolvedValue({ status: 'approved' });
        const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
        renderGate();
        promoted();

        await typePassword(user);

        expect(
            await screen.findByText('Крок 2 з 2 — підтвердження в Telegram'),
        ).toBeInTheDocument();
        await act(() => vi.advanceTimersByTimeAsync(CONFIRM_POLL_MS));
        expect(foremanApi.getAuthStatus).toHaveBeenCalledWith('poll-1');
        expect(screen.getByRole('alertdialog')).toBeInTheDocument();

        await act(() => vi.advanceTimersByTimeAsync(CONFIRM_POLL_MS));
        expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    });

    it('says the confirmation ran out and sends the person to sign in', async () => {
        vi.mocked(authApi.setPromotionPassword).mockResolvedValue({
            status: 'success',
            ended: 2,
            step: 'confirm',
            post: 'Старший зварник',
            reset: false,
            poll_token: 'poll-2',
        });
        vi.mocked(foremanApi.getAuthStatus).mockRejectedValue(
            new ApiError(404, { detail: 'Сесія закінчилась' }),
        );
        const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
        renderGate();
        promoted();

        await typePassword(user);
        await screen.findByText('Крок 2 з 2 — підтвердження в Telegram');
        await act(() => vi.advanceTimersByTimeAsync(CONFIRM_POLL_MS));

        expect(screen.getByRole('alert')).toHaveTextContent('Час на підтвердження минув');
        await user.click(screen.getByRole('button', { name: 'Увійти з новим паролем' }));
        expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
        expect(screen.getByTestId('where')).toHaveTextContent(/^\/$/);
    });

    it('says the refused password was taken off and sends the person back to the door', async () => {
        // «Х-4b» (09.10.2026): «Це не я» takes the password off on the server,
        // so the screen must not promise that it was kept.
        vi.mocked(authApi.setPromotionPassword).mockResolvedValue({
            status: 'success',
            ended: 2,
            step: 'confirm',
            post: 'Старший зварник',
            reset: false,
            poll_token: 'poll-3',
        });
        vi.mocked(foremanApi.getAuthStatus).mockResolvedValue({ status: 'denied' });
        const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
        renderGate();
        promoted();

        await typePassword(user);
        await screen.findByText('Крок 2 з 2 — підтвердження в Telegram');
        await act(() => vi.advanceTimersByTimeAsync(CONFIRM_POLL_MS));

        expect(screen.getByRole('alert')).toHaveTextContent(CONFIRM_DENIED);
        expect(
            screen.queryByRole('button', { name: 'Увійти з новим паролем' }),
        ).not.toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Повернутися до входу' }));
        expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    });

    it('signs out from either step', async () => {
        vi.mocked(authApi.logout).mockResolvedValue({ status: 'success' });
        const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
        renderGate();
        promoted({ step: 'telegram' });

        await user.click(screen.getByRole('button', { name: 'Вийти' }));

        expect(authApi.logout).toHaveBeenCalled();
        expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    });

    it('never stands in front of a station', () => {
        renderGate('/station/1_1');
        promoted();

        expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    });
});
