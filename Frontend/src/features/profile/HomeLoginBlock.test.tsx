/**
 * «Вхід з дому» in «Мій профіль» («СК-45», D5 + P-151 A1): the server's sentence
 * instead of a button that would fail, one button that names its act, the A1
 * sentence after a PUT the server took, the field kept after one it refused.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { homeApi, type HomeLoginState } from '@/api/home.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import HomeLoginBlock from './HomeLoginBlock';

vi.mock('@/api/home.api', () => ({
    homeApi: {
        blockState: vi.fn(),
        setPassword: vi.fn(),
        switchOff: vi.fn(),
        endSession: vi.fn(),
    },
}));

const OFF: HomeLoginState = {
    status: 'success',
    available: true,
    enabled: false,
    set_at: null,
    reason: null,
    sessions: [],
};

const ON: HomeLoginState = {
    ...OFF,
    enabled: true,
    set_at: '2026-11-16T09:12:00+02:00',
    sessions: [
        {
            id: 31,
            device_label: 'Chrome на Android',
            created_at: '2026-11-16T09:12:00+02:00',
            last_seen_at: '2026-11-16T09:40:00+02:00',
            expires_at: '2027-02-14T09:12:00+02:00',
        },
    ],
};

function renderBlock() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>
                    <HomeLoginBlock />
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>,
    );
}

describe('HomeLoginBlock', () => {
    beforeEach(() => {
        vi.mocked(homeApi.blockState).mockReset();
        vi.mocked(homeApi.setPassword).mockReset();
        vi.mocked(homeApi.endSession).mockReset();
    });

    it.each([
        'Спочатку підключіть Telegram',
        'Відскануйте код зі столу',
        'Telegram змінився — задайте пароль ще раз',
        'Вхід з дому зараз вимкнено на заводі',
    ])('draws «%s» instead of a button that would fail', async (reason) => {
        vi.mocked(homeApi.blockState).mockResolvedValue({ ...OFF, available: false, reason });
        renderBlock();

        expect(await screen.findByText(reason)).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Увімкнути вхід з дому' })).toBeNull();
        expect(screen.queryByLabelText('Пароль для входу з дому')).toBeNull();
    });

    it('switching on says until when this phone is remembered, from the server answer', async () => {
        const user = userEvent.setup();
        vi.mocked(homeApi.blockState).mockResolvedValue(OFF);
        vi.mocked(homeApi.setPassword).mockResolvedValue({
            ...ON,
            expires_at: '2027-02-14T09:12:00+02:00',
        });
        renderBlock();

        await user.type(await screen.findByLabelText('Пароль для входу з дому'), 'ліхтар-2026');
        await user.click(screen.getByRole('button', { name: 'Увімкнути вхід з дому' }));

        expect(homeApi.setPassword).toHaveBeenCalledWith('ліхтар-2026');
        expect(await screen.findByRole('status')).toHaveTextContent(
            "Вхід з дому увімкнено. Цей телефон пам'ятає вас до 14.02.2027.",
        );
        // Now a password exists: the field asks for a new one, the button says so.
        expect(screen.getByLabelText('Новий пароль для входу з дому')).toHaveValue('');
        expect(screen.getByRole('button', { name: 'Задати новий пароль' })).toBeInTheDocument();
    });

    it('a refused PUT keeps the field and says the server sentence', async () => {
        const user = userEvent.setup();
        const refusal =
            'Пароль не може бути вашим номером телефону, табельним номером чи іменем — придумайте інший.';
        vi.mocked(homeApi.blockState).mockResolvedValue(OFF);
        vi.mocked(homeApi.setPassword).mockRejectedValue(new ApiError(422, { detail: refusal }));
        renderBlock();

        await user.type(await screen.findByLabelText('Пароль для входу з дому'), 'Ковальчук1');
        await user.click(screen.getByRole('button', { name: 'Увімкнути вхід з дому' }));

        expect(await screen.findByText(refusal)).toBeInTheDocument();
        expect(screen.getByLabelText('Пароль для входу з дому')).toHaveValue('Ковальчук1');
        expect(screen.queryByRole('status')).toBeNull();
    });

    it('a password under the floor is refused before it spends one of five writes', async () => {
        const user = userEvent.setup();
        vi.mocked(homeApi.blockState).mockResolvedValue(OFF);
        renderBlock();

        await user.type(await screen.findByLabelText('Пароль для входу з дому'), 'коротко');
        await user.click(screen.getByRole('button', { name: 'Увімкнути вхід з дому' }));

        expect(
            await screen.findByText('Пароль має містити щонайменше 8 символів.'),
        ).toBeInTheDocument();
        expect(homeApi.setPassword).not.toHaveBeenCalled();
    });

    it('lists the live home sessions and ends one with «Вийти»', async () => {
        const user = userEvent.setup();
        vi.mocked(homeApi.blockState).mockResolvedValue(ON);
        vi.mocked(homeApi.endSession).mockResolvedValue();
        renderBlock();

        const row = (await screen.findByText('Chrome на Android')).closest('li');
        expect(row).not.toBeNull();
        expect(within(row as HTMLElement).getByText(/діє до 14\.02\.2027/)).toBeInTheDocument();
        await user.click(within(row as HTMLElement).getByRole('button', { name: 'Вийти' }));

        await waitFor(() => expect(homeApi.endSession).toHaveBeenCalledWith(31));
    });
});
