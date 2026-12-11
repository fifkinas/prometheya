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

import { ApiError } from '@/api/client';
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

    it('a right password with no Telegram shows the bind link and names the chat it bound', async () => {
        // «СК-53»: the door answers the bind link instead of a refusal; the
        // screen polls the same session, and a chat bound on the way in is
        // named before anybody is let through.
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
        const { result } = renderHook(() => useForemanLogin({ onLogin }));

        act(() => result.current.actions.handleCodeInput('42'));
        await act(() => result.current.actions.requestAuth());

        expect(result.current.state.step).toBe('BIND');
        expect(result.current.state.bindLink).toBe(
            'https://t.me/prometeya_auth_Bot?start=bind_abc',
        );
        expect(result.current.state.expiresAt).toBe('2026-12-11T10:10:00+02:00');

        getStatus.mockResolvedValue({ status: 'approved', telegram: '@new_phone' });
        await act(() => vi.advanceTimersByTimeAsync(2100));

        expect(getStatus).toHaveBeenCalledWith('poll-bind');
        expect(result.current.state.step).toBe('BOUND');
        expect(result.current.state.boundName).toBe('@new_phone');
        expect(onLogin).not.toHaveBeenCalled();

        act(() => result.current.actions.continueAfterBound());
        expect(onLogin).toHaveBeenCalledWith('42');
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
