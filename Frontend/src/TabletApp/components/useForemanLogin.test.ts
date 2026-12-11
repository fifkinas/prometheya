/**
 * The management sign-in machine: code + PIN, then a Telegram confirmation.
 *
 * Since owner decision D-2 this hook is the only password login in the
 * product — the kiosk viewMode that used to host it is gone and
 * /foreman-dashboard renders it directly. These tests pin the 2FA choreography:
 * the poll token alone must never log anyone in; only the backend flipping the
 * session to approved may.
 */

import { act } from 'react';
import { renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ApiError, NetworkError } from '@/api/client';
import { foremanApi } from '@/api/foreman.api';

import { useForemanLogin } from './useForemanLogin';

afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
});

describe('useForemanLogin', () => {
    it('keeps only digits in the code but lets the password be free text', () => {
        const { result } = renderHook(() => useForemanLogin({ onLogin: vi.fn() }));

        act(() => result.current.actions.handleCodeInput('a1b2c3'));
        // Not digits-only any more: seniors and management use real passwords.
        act(() => result.current.actions.handlePinInput('P@ssw0rd-довгий'));

        expect(result.current.state.localCode).toBe('123');
        expect(result.current.state.pinCode).toBe('P@ssw0rd-довгий');
    });

    it('sends a ticket instead of a payroll number when it has one', async () => {
        // The phone asks for a phone number, so /auth/identify has already
        // settled who this is. Sending the number the browser does not hold
        // would be sending an empty string.
        const requestAuth = vi.spyOn(foremanApi, 'requestAuth').mockResolvedValue({
            status: 'pending',
            poll_token: 'poll-1',
        });
        const { result } = renderHook(() =>
            useForemanLogin({ onLogin: vi.fn(), ticket: 'ticket-1' }),
        );

        act(() => result.current.actions.handlePinInput('1234'));
        await act(() => result.current.actions.requestAuth());

        expect(requestAuth).toHaveBeenCalledWith({ ticket: 'ticket-1' }, '1234');
        expect(result.current.state.hasTicket).toBe(true);
    });

    it('still sends the payroll number at the wall tablet', async () => {
        const requestAuth = vi.spyOn(foremanApi, 'requestAuth').mockResolvedValue({
            status: 'pending',
            poll_token: 'poll-1',
        });
        const { result } = renderHook(() => useForemanLogin({ onLogin: vi.fn() }));

        act(() => result.current.actions.handleCodeInput('42'));
        act(() => result.current.actions.handlePinInput('1234'));
        await act(() => result.current.actions.requestAuth());

        expect(requestAuth).toHaveBeenCalledWith({ foremanCode: '42' }, '1234');
        expect(result.current.state.hasTicket).toBe(false);
    });

    it('caps the password at 72 characters, the bcrypt input limit', () => {
        const { result } = renderHook(() => useForemanLogin({ onLogin: vi.fn() }));

        act(() => result.current.actions.handlePinInput('x'.repeat(100)));

        expect(result.current.state.pinCode).toHaveLength(72);
    });

    it('moves to WAITING after the PIN passes and logs in once Telegram approves', async () => {
        // Fake timers from the start: the hook registers its poll interval on
        // mount-time globals, so swapping clocks later would miss it.
        vi.useFakeTimers();
        vi.spyOn(foremanApi, 'requestAuth').mockResolvedValue({
            status: 'pending',
            poll_token: 'poll-1',
        });
        const getStatus = vi
            .spyOn(foremanApi, 'getAuthStatus')
            .mockResolvedValue({ status: 'pending' });
        const onLogin = vi.fn();
        const { result } = renderHook(() => useForemanLogin({ onLogin }));

        act(() => result.current.actions.handleCodeInput('42'));
        act(() => result.current.actions.handlePinInput('1234'));
        await act(() => result.current.actions.requestAuth());

        expect(result.current.state.step).toBe('WAITING');
        // The correct PIN alone must not log anyone in — that is the point of 2FA.
        await act(() => vi.advanceTimersByTimeAsync(2100));
        expect(onLogin).not.toHaveBeenCalled();

        getStatus.mockResolvedValue({ status: 'approved' });
        await act(() => vi.advanceTimersByTimeAsync(2100));

        expect(onLogin).toHaveBeenCalledWith('42');
    });

    it.each([
        [404, 'Невірний номер або пароль'],
        // «СК-51»: a lock names the minute it ends, and the form says it as sent.
        [
            429,
            'Вхід закрито до 15:47: три невдалі спроби. Зачекайте до цього часу — зараз не спрацює навіть правильний пароль.',
        ],
        [429, 'Забагато спроб входу. Спробуйте знову після 15:52 — до цього часу вхід не працює.'],
        [410, 'Сторінка застаріла — введіть номер телефону ще раз.'],
    ])('a %i refusal shows its sentence and stays on the form', async (status, detail) => {
        vi.spyOn(foremanApi, 'requestAuth').mockRejectedValue(new ApiError(status, { detail }));
        const { result } = renderHook(() => useForemanLogin({ onLogin: vi.fn() }));

        await act(() => result.current.actions.requestAuth());

        expect(result.current.state.step).toBe('INPUT');
        expect(result.current.state.errorMsg).toBe(detail);
        expect(result.current.state.showTgBinding).toBe(false);
    });

    it('a right password with no Telegram shows the bind link, asks for the code and names the chat', async () => {
        // «СК-53»: the door answers the bind link instead of a refusal. The
        // link binds nothing (P-197.1): the bot sends the chat four digits, the
        // screen asks for them, and only the poll's «approved» lets anybody
        // through, naming the chat first.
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
        const submit = vi
            .spyOn(foremanApi, 'submitBindCode')
            .mockResolvedValue({ status: 'approved' });
        const onLogin = vi.fn();
        const { result } = renderHook(() => useForemanLogin({ onLogin }));

        act(() => result.current.actions.handleCodeInput('42'));
        await act(() => result.current.actions.requestAuth());

        expect(result.current.state.step).toBe('BIND');
        expect(result.current.state.bindLink).toBe(
            'https://t.me/prometeya_auth_Bot?start=bind_abc',
        );
        expect(result.current.state.expiresAt).toBe('2026-12-11T10:10:00+02:00');

        getStatus.mockResolvedValue({
            status: 'enter_code',
            telegram: '@new_phone',
            expires_at: '2026-12-11T10:09:30+02:00',
        });
        await act(() => vi.advanceTimersByTimeAsync(2100));

        expect(getStatus).toHaveBeenCalledWith('poll-bind');
        expect(result.current.state.step).toBe('CODE');
        expect(result.current.state.codeChat).toBe('@new_phone');
        expect(result.current.state.expiresAt).toBe('2026-12-11T10:09:30+02:00');

        act(() => result.current.actions.handleBindCodeInput('12a345'));
        expect(result.current.state.bindCode).toBe('1234');
        await act(() => result.current.actions.submitBindCode());

        expect(submit).toHaveBeenCalledWith('poll-bind', '1234');
        // The right code is no sign-in yet: the poll carries the cookie.
        expect(result.current.state.step).toBe('CODE');
        expect(result.current.state.codeAccepted).toBe(true);
        expect(onLogin).not.toHaveBeenCalled();

        getStatus.mockResolvedValue({ status: 'approved', telegram: '@new_phone' });
        await act(() => vi.advanceTimersByTimeAsync(2100));

        expect(result.current.state.step).toBe('BOUND');
        expect(result.current.state.boundName).toBe('@new_phone');
        expect(onLogin).not.toHaveBeenCalled();

        act(() => result.current.actions.continueAfterBound());
        expect(onLogin).toHaveBeenCalledWith('42');
    });

    async function atTheCodeStep() {
        vi.useFakeTimers();
        vi.spyOn(foremanApi, 'requestAuth').mockResolvedValue({
            status: 'bind_telegram',
            link: 'https://t.me/prometeya_auth_Bot?start=bind_abc',
            poll: 'poll-bind',
            expires_at: '2026-12-11T10:10:00+02:00',
        });
        const getStatus = vi.spyOn(foremanApi, 'getAuthStatus').mockResolvedValue({
            status: 'enter_code',
            telegram: '@new_phone',
            expires_at: '2026-12-11T10:09:30+02:00',
        });
        const onLogin = vi.fn();
        const hook = renderHook(() => useForemanLogin({ onLogin }));
        await act(() => hook.result.current.actions.requestAuth());
        await act(() => vi.advanceTimersByTimeAsync(2100));
        expect(hook.result.current.state.step).toBe('CODE');
        act(() => hook.result.current.actions.handleBindCodeInput('1234'));
        return { ...hook, getStatus, onLogin };
    }

    it('a miss stays on the code with the tries left and an empty field', async () => {
        const { result, onLogin } = await atTheCodeStep();
        vi.spyOn(foremanApi, 'submitBindCode').mockRejectedValue(
            new ApiError(400, { detail: 'Код не збігається. Залишилось спроб: 4.' }),
        );

        await act(() => result.current.actions.submitBindCode());

        expect(result.current.state.step).toBe('CODE');
        expect(result.current.state.codeError).toBe('Код не збігається. Залишилось спроб: 4.');
        expect(result.current.state.bindCode).toBe('');
        expect(result.current.state.codeAccepted).toBe(false);
        expect(onLogin).not.toHaveBeenCalled();
    });

    it('the fifth miss sends the person back to the number with the burnt sentence', async () => {
        const { result, getStatus } = await atTheCodeStep();
        const burnt = "Код введено неправильно п'ять разів. Почніть вхід ще раз.";
        vi.spyOn(foremanApi, 'submitBindCode').mockRejectedValue(
            new ApiError(410, { detail: burnt }),
        );

        await act(() => result.current.actions.submitBindCode());

        expect(result.current.state.step).toBe('INPUT');
        expect(result.current.state.errorMsg).toBe(burnt);
        expect(result.current.state.codeChat).toBe('');
        getStatus.mockClear();
        await act(() => vi.advanceTimersByTimeAsync(2100));
        expect(getStatus).not.toHaveBeenCalled();
    });

    it('a right code with an old Telegram on the account waits for its «Так»', async () => {
        const { result, getStatus, onLogin } = await atTheCodeStep();
        vi.spyOn(foremanApi, 'submitBindCode').mockResolvedValue({ status: 'old_chat_asked' });

        await act(() => result.current.actions.submitBindCode());

        expect(result.current.state.step).toBe('OLD_CHAT');
        getStatus.mockResolvedValue({ status: 'old_chat_asked' });
        await act(() => vi.advanceTimersByTimeAsync(2100));
        expect(result.current.state.step).toBe('OLD_CHAT');

        getStatus.mockResolvedValue({ status: 'approved', telegram: '@new_phone' });
        await act(() => vi.advanceTimersByTimeAsync(2100));
        expect(result.current.state.step).toBe('BOUND');
        expect(onLogin).not.toHaveBeenCalled();
    });

    it('a code that never reached the server keeps the digits and says why', async () => {
        const { result } = await atTheCodeStep();
        vi.spyOn(foremanApi, 'submitBindCode').mockRejectedValue(
            new NetworkError("Помилка з'єднання з сервером. Перевірте підключення."),
        );

        await act(() => result.current.actions.submitBindCode());

        expect(result.current.state.step).toBe('CODE');
        expect(result.current.state.bindCode).toBe('1234');
        expect(result.current.state.codeError).toBe(
            "Помилка з'єднання з сервером. Перевірте підключення.",
        );
        expect(result.current.state.codeAccepted).toBe(false);
    });

    it('a refused Telegram send opens the binding screen too, with its own wording', async () => {
        // The backend answers 502 when Telegram itself rejects the message
        // (deleted chat, stale chat id). The error text tells the person to
        // open the bot — so the screen must actually offer the bot buttons.
        vi.spyOn(foremanApi, 'requestAuth').mockRejectedValue(
            new ApiError(502, {
                detail:
                    'Не вдалося надіслати повідомлення в Telegram. Відкрийте чат ' +
                    'з ботом, натисніть /start і спробуйте ввійти ще раз.',
            }),
        );
        const { result } = renderHook(() => useForemanLogin({ onLogin: vi.fn() }));

        await act(() => result.current.actions.requestAuth());

        expect(result.current.state.step).toBe('INPUT');
        expect(result.current.state.showTgBinding).toBe(true);
    });

    it('a denial from Telegram ends the wait without logging in', async () => {
        vi.useFakeTimers();
        vi.spyOn(foremanApi, 'requestAuth').mockResolvedValue({
            status: 'pending',
            poll_token: 'poll-1',
        });
        vi.spyOn(foremanApi, 'getAuthStatus').mockResolvedValue({ status: 'denied' });
        const onLogin = vi.fn();
        const { result } = renderHook(() => useForemanLogin({ onLogin }));

        await act(() => result.current.actions.requestAuth());
        await act(() => vi.advanceTimersByTimeAsync(2100));

        expect(result.current.state.step).toBe('INPUT');
        expect(result.current.state.errorMsg).toBe('Вхід відхилено через Telegram.');
        expect(onLogin).not.toHaveBeenCalled();
    });

    it('a burnt session ends the wait and asks to start over', async () => {
        vi.useFakeTimers();
        vi.spyOn(foremanApi, 'requestAuth').mockResolvedValue({
            status: 'pending',
            poll_token: 'poll-1',
        });
        vi.spyOn(foremanApi, 'getAuthStatus').mockRejectedValue(new ApiError(404, {}));
        const onLogin = vi.fn();
        const { result } = renderHook(() => useForemanLogin({ onLogin }));

        await act(() => result.current.actions.requestAuth());
        await act(() => vi.advanceTimersByTimeAsync(2100));

        expect(result.current.state.step).toBe('INPUT');
        expect(result.current.state.errorMsg).toBe('Час підтвердження минув. Спробуйте ще раз.');
        expect(onLogin).not.toHaveBeenCalled();
    });
});
