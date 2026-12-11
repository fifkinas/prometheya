/**
 * The bind-code screen of the management door («СК-53», P-197.1): the bot's
 * link binds nothing, so the screen flips to a four-digit field, names the
 * chat that has the code, and says each refusal in the server's words. A
 * right code is not called done until the poll's «approved» (invariant 29).
 */

import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { foremanApi } from '@/api/foreman.api';

import ForemanLogin from './ForemanLogin';

afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
});

async function toTheCodeScreen() {
    vi.useFakeTimers();
    vi.spyOn(foremanApi, 'requestAuth').mockResolvedValue({
        status: 'bind_telegram',
        link: 'https://t.me/prometeya_auth_Bot?start=bind_abc',
        poll: 'poll-bind',
        expires_at: '2026-12-11T10:10:00+02:00',
    });
    const getStatus = vi
        .spyOn(foremanApi, 'getAuthStatus')
        .mockResolvedValue({ status: 'pending' });
    const onLogin = vi.fn();
    render(<ForemanLogin onLogin={onLogin} onBack={vi.fn()} />);

    fireEvent.change(screen.getByLabelText('Табельний номер'), { target: { value: '42' } });
    fireEvent.change(screen.getByLabelText('Пароль'), { target: { value: '1234' } });
    fireEvent.click(screen.getByRole('button', { name: 'Увійти' }));
    await act(() => vi.advanceTimersByTimeAsync(0));

    expect(
        screen.getByText(
            'У Telegram натисніть кнопку внизу («Start» або «Розпочати»). Бот надішле код із чотирьох цифр: введіть його тут, до 10:10.',
        ),
    ).toBeInTheDocument();

    getStatus.mockResolvedValue({
        status: 'enter_code',
        telegram: '@new_phone',
        expires_at: '2026-12-11T10:09:30+02:00',
    });
    await act(() => vi.advanceTimersByTimeAsync(2100));
    return { getStatus, onLogin };
}

async function typeAndSend(code: string) {
    fireEvent.change(screen.getByLabelText('Код із Telegram'), { target: { value: code } });
    fireEvent.click(screen.getByRole('button', { name: 'Підключити Telegram' }));
    await act(() => vi.advanceTimersByTimeAsync(0));
}

describe('ForemanLogin: the bind code', () => {
    it('flips to the code field and names the chat the code went to', async () => {
        await toTheCodeScreen();

        expect(
            screen.getByRole('heading', { name: 'Введіть код із Telegram' }),
        ).toBeInTheDocument();
        expect(
            screen.getByText('Бот надіслав чотири цифри в Telegram @new_phone. Код діє до 10:09.'),
        ).toBeInTheDocument();
        const field = screen.getByLabelText('Код із Telegram');
        expect(field).toHaveAttribute('inputmode', 'numeric');
        expect(field).toHaveAttribute('autocomplete', 'one-time-code');
        expect(
            screen.getByText(
                'Вводьте тільки код зі свого Telegram. Код не прийшов? Почніть вхід ще раз: сайт дасть нове посилання.',
            ),
        ).toBeInTheDocument();
    });

    it('shows the tries left after a miss and clears the field', async () => {
        await toTheCodeScreen();
        vi.spyOn(foremanApi, 'submitBindCode').mockRejectedValue(
            new ApiError(400, { detail: 'Код не збігається. Залишилось спроб: 3.' }),
        );

        await typeAndSend('0000');

        expect(screen.getByText('Код не збігається. Залишилось спроб: 3.')).toBeInTheDocument();
        expect(screen.getByLabelText('Код із Telegram')).toHaveValue('');
        expect(
            screen.getByRole('heading', { name: 'Введіть код із Telegram' }),
        ).toBeInTheDocument();
    });

    it('goes back to the number with the burnt sentence after the fifth miss', async () => {
        await toTheCodeScreen();
        const burnt = "Код введено неправильно п'ять разів. Почніть вхід ще раз.";
        vi.spyOn(foremanApi, 'submitBindCode').mockRejectedValue(
            new ApiError(410, { detail: burnt }),
        );

        await typeAndSend('0000');

        expect(screen.getByText(burnt)).toBeInTheDocument();
        expect(screen.getByLabelText('Пароль')).toBeInTheDocument();
        expect(screen.queryByLabelText('Код із Telegram')).not.toBeInTheDocument();
    });

    it('says the old Telegram has to press «Так» when the account had one', async () => {
        await toTheCodeScreen();
        vi.spyOn(foremanApi, 'submitBindCode').mockResolvedValue({ status: 'old_chat_asked' });

        await typeAndSend('1234');

        expect(
            screen.getByText(
                'Код прийнято. Старий Telegram цього запису має підтвердити заміну: натисніть у ньому «Так». Немає до нього доступу - керівник зміни або директор відключить його.',
            ),
        ).toBeInTheDocument();
        expect(screen.queryByLabelText('Код із Telegram')).not.toBeInTheDocument();
    });

    it('lets nobody through on a right code until the poll approves, then names the chat', async () => {
        const { getStatus, onLogin } = await toTheCodeScreen();
        const submit = vi
            .spyOn(foremanApi, 'submitBindCode')
            .mockResolvedValue({ status: 'approved' });

        await typeAndSend('1234');

        expect(submit).toHaveBeenCalledWith('poll-bind', '1234');
        expect(
            screen.getByRole('heading', { name: 'Введіть код із Telegram' }),
        ).toBeInTheDocument();
        expect(onLogin).not.toHaveBeenCalled();

        getStatus.mockResolvedValue({ status: 'approved', telegram: '@new_phone' });
        await act(() => vi.advanceTimersByTimeAsync(2100));

        expect(screen.getByRole('heading', { name: 'Вхід підтверджено' })).toBeInTheDocument();
        expect(
            screen.getByText('Підключено Telegram: @new_phone. Не ваш - скажіть керівнику зміни.'),
        ).toBeInTheDocument();
        expect(onLogin).not.toHaveBeenCalled();
    });
});
