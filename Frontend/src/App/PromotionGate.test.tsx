import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { authApi } from '@/api/authService';
import { announcePromotionPending } from '@/api/client';

import { PromotionGate, TELEGRAM_POLL_MS } from './PromotionGate';

vi.mock('@/api/authService', () => ({
    authApi: { setPromotionPassword: vi.fn(), getPromotion: vi.fn(), logout: vi.fn() },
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
    await user.type(screen.getByLabelText('Код від керівника'), '123 456');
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
        expect(screen.getByText('Крок 1 з 2 - пароль')).toBeInTheDocument();
    });

    it('asks for the code from the keeper and names who reads it («СК-54», D20)', () => {
        renderGate();
        promoted();

        expect(screen.getByLabelText('Код від керівника')).toBeInTheDocument();
        expect(
            screen.getByText(
                'Вас підвищено: тепер ви входите за паролем. Придумайте його тут. Код вам прочитає керівник зміни або директор.',
            ),
        ).toBeInTheDocument();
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

    it('sends the person to the door after the password and opens the post once Telegram is bound', async () => {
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

        expect(authApi.setPromotionPassword).toHaveBeenCalledWith(PASSWORD, '123456');
        expect(await screen.findByText('Крок 2 з 2 - Telegram')).toBeInTheDocument();
        // «СК-53»: no bot link here; the door gives the bind button after the password.
        expect(screen.queryByRole('link', { name: /Telegram/ })).toBeNull();
        expect(screen.getByText(/сайт дасть\s+кнопку Telegram/)).toBeInTheDocument();

        await act(() => vi.advanceTimersByTimeAsync(TELEGRAM_POLL_MS));
        expect(screen.getByRole('alertdialog')).toBeInTheDocument();

        await act(() => vi.advanceTimersByTimeAsync(TELEGRAM_POLL_MS));
        expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
        expect(screen.getByTestId('where')).toHaveTextContent(/^\/$/);
    });

    it('signs out from either step', async () => {
        vi.mocked(authApi.logout).mockResolvedValue({ status: 'success' });
        const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
        renderGate();
        promoted({ step: 'telegram' });

        await user.click(screen.getByRole('button', { name: 'Вийти' }));
        await act(() => vi.advanceTimersByTimeAsync(0));

        expect(authApi.logout).toHaveBeenCalled();
        expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    });

    it('never stands in front of a station', () => {
        renderGate('/station/1_1');
        promoted();

        expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    });
});
