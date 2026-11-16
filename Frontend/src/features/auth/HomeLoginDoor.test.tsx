/**
 * «Увійти з дому за паролем» («СК-45», D6): the form, the wait for the press in
 * Telegram, and every way back to the form — each in the server's words, the
 * password cleared and the number kept.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { homeApi } from '@/api/home.api';
import { homeKeys } from '@/api/queryKeys';
import { HomeLoginDoor } from './HomeLoginDoor';

vi.mock('@/api/home.api', () => ({
    homeApi: { login: vi.fn(), loginStatus: vi.fn() },
}));

const NUMBER = '+380501112233';

function renderDoor(notice: string | null = null) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
    const onBack = vi.fn();
    render(
        <QueryClientProvider client={queryClient}>
            <HomeLoginDoor contact={NUMBER} onBack={onBack} notice={notice} pollMs={5} />
        </QueryClientProvider>,
    );
    return { invalidate, onBack, queryClient };
}

async function sendPassword(user: ReturnType<typeof userEvent.setup>, password = 'ліхтар-2026') {
    await user.type(screen.getByLabelText('Пароль для входу з дому'), password);
    await user.click(screen.getByRole('button', { name: 'Надіслати запит у Telegram' }));
}

describe('HomeLoginDoor', () => {
    beforeEach(() => {
        vi.mocked(homeApi.login).mockReset();
        vi.mocked(homeApi.loginStatus).mockReset();
    });

    it('sends the number it was given with the password, and waits for the press', async () => {
        const user = userEvent.setup();
        vi.mocked(homeApi.login).mockResolvedValue('poll-1');
        vi.mocked(homeApi.loginStatus).mockResolvedValue({ status: 'pending' });
        renderDoor();

        expect(screen.getByText(NUMBER)).toBeInTheDocument();
        await sendPassword(user);

        expect(homeApi.login).toHaveBeenCalledWith(NUMBER, 'ліхтар-2026');
        expect(
            await screen.findByRole('heading', { name: 'Підтвердьте вхід у Telegram' }),
        ).toBeInTheDocument();
        expect(screen.getByRole('status')).toHaveTextContent(/Запит надіслано о \d{2}:\d{2}/);
        await waitFor(() => expect(homeApi.loginStatus).toHaveBeenCalledWith('poll-1'));
        // One pending login per browser: the form is gone while it waits.
        expect(screen.queryByLabelText('Пароль для входу з дому')).not.toBeInTheDocument();
    });

    it('a confirmed press asks the cabinet its question again', async () => {
        const user = userEvent.setup();
        vi.mocked(homeApi.login).mockResolvedValue('poll-1');
        vi.mocked(homeApi.loginStatus)
            .mockResolvedValueOnce({ status: 'pending' })
            .mockResolvedValueOnce({ status: 'success', expires_at: '2027-02-14T10:00:00+02:00' });
        const { invalidate } = renderDoor();

        await sendPassword(user);

        await waitFor(() =>
            expect(invalidate).toHaveBeenCalledWith({ queryKey: homeKeys.session() }),
        );
    });

    it('a confirmed press forgets reads left from an earlier session in this tab', async () => {
        const user = userEvent.setup();
        vi.mocked(homeApi.login).mockResolvedValue('poll-1');
        vi.mocked(homeApi.loginStatus).mockResolvedValueOnce({
            status: 'success',
            expires_at: '2027-02-14T10:00:00+02:00',
        });
        const { invalidate, queryClient } = renderDoor();
        queryClient.setQueryData(homeKeys.profile(), { full_name: 'Попередня Людина' });
        queryClient.setQueryData(homeKeys.pay('2026-11-01'), { days: [] });

        await sendPassword(user);

        await waitFor(() =>
            expect(invalidate).toHaveBeenCalledWith({ queryKey: homeKeys.session() }),
        );
        expect(queryClient.getQueryData(homeKeys.profile())).toBeUndefined();
        expect(queryClient.getQueryData(homeKeys.pay('2026-11-01'))).toBeUndefined();
    });

    it('a refused press returns to the form with the server sentence, the number kept', async () => {
        const user = userEvent.setup();
        vi.mocked(homeApi.login).mockResolvedValue('poll-1');
        vi.mocked(homeApi.loginStatus).mockResolvedValue({
            status: 'denied',
            detail: 'Вхід відхилено в Telegram.',
        });
        renderDoor();

        await sendPassword(user);

        expect(await screen.findByText('Вхід відхилено в Telegram.')).toBeInTheDocument();
        expect(screen.getByLabelText('Пароль для входу з дому')).toHaveValue('');
        expect(screen.getByText(NUMBER)).toBeInTheDocument();
    });

    it('five minutes gone reads the server expiry sentence on the form', async () => {
        const user = userEvent.setup();
        vi.mocked(homeApi.login).mockResolvedValue('poll-1');
        vi.mocked(homeApi.loginStatus).mockResolvedValue({
            status: 'expired',
            detail: 'Час підтвердження минув. Введіть пароль ще раз.',
        });
        renderDoor();

        await sendPassword(user);

        expect(
            await screen.findByText('Час підтвердження минув. Введіть пароль ще раз.'),
        ).toBeInTheDocument();
        expect(screen.getByLabelText('Пароль для входу з дому')).toHaveValue('');
    });

    it.each([
        [404, 'Невірний номер або пароль'],
        [429, 'Забагато невдалих спроб. Спробуйте пізніше.'],
        [503, 'Вхід з дому тимчасово недоступний'],
    ])('a %i on the password reads its own sentence and clears the field', async (code, text) => {
        const user = userEvent.setup();
        vi.mocked(homeApi.login).mockRejectedValue(new ApiError(code, { detail: text }));
        renderDoor();

        await sendPassword(user);

        expect(await screen.findByText(text)).toBeInTheDocument();
        expect(screen.getByLabelText('Пароль для входу з дому')).toHaveValue('');
        expect(screen.getByText(NUMBER)).toBeInTheDocument();
        expect(homeApi.loginStatus).not.toHaveBeenCalled();
    });

    it('«Скасувати» drops the old poll token: it is never asked again', async () => {
        const user = userEvent.setup();
        vi.mocked(homeApi.login)
            .mockResolvedValueOnce('poll-old')
            .mockResolvedValueOnce('poll-new');
        vi.mocked(homeApi.loginStatus).mockResolvedValue({ status: 'pending' });
        renderDoor();

        await sendPassword(user);
        await waitFor(() => expect(homeApi.loginStatus).toHaveBeenCalledWith('poll-old'));
        await user.click(screen.getByRole('button', { name: 'Скасувати' }));

        await sendPassword(user);
        await waitFor(() => expect(homeApi.loginStatus).toHaveBeenCalledWith('poll-new'));
        vi.mocked(homeApi.loginStatus).mockClear();
        await waitFor(() => expect(homeApi.loginStatus).toHaveBeenCalled());
        expect(homeApi.loginStatus).not.toHaveBeenCalledWith('poll-old');
    });

    it('opens with the server sentence about a session that ended on day 90', () => {
        const sentence =
            'Вхід з дому діяв 90 днів — введіть пароль ще раз. Забули пароль — задайте новий на заводі: «Мій профіль» → «Вхід з дому».';
        renderDoor(sentence);

        expect(screen.getByRole('status')).toHaveTextContent(sentence);
    });
});
