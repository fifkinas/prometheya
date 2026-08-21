/**
 * The one login screen, on the two things MobileAuth's own tests do not reach:
 * the email half of the contact field, and what the bot link actually carries.
 *
 * That second one is the security half of the whole stage. The server hands
 * out a Telegram ticket for a worker only when the browser holds a scanned
 * code on the plant LAN, because redeeming one binds a chat to an account and
 * greets it by name and payroll number. This file pins what the screen does
 * with both answers — a ticket, and none.
 */

import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { authApi } from '@/api/authService';
import { ToastProvider } from '@/components/ui';
import { UnifiedLogin } from './UnifiedLogin';

vi.mock('@/api/authService', () => ({
    authApi: { identify: vi.fn() },
}));

function renderLogin(over: Partial<Parameters<typeof UnifiedLogin>[0]> = {}) {
    return render(
        <ToastProvider>
            <UnifiedLogin
                hasQrSession={false}
                sessionId={null}
                onWorkerLogin={vi.fn()}
                onManagementLogin={vi.fn()}
                isSubmitting={false}
                {...over}
            />
        </ToastProvider>,
    );
}

function answersTelegram(telegramTicket: string | null) {
    vi.mocked(authApi.identify).mockResolvedValue({
        status: 'success',
        outcome: 'telegram',
        login_ticket: null,
        telegram_ticket: telegramTicket,
        role_label: null,
    });
}

beforeEach(() => {
    vi.mocked(authApi.identify).mockReset();
});

describe('UnifiedLogin contact field', () => {
    it('switches to email and asks the server with what was typed', async () => {
        const user = userEvent.setup();
        answersTelegram(null);
        renderLogin();

        await user.click(screen.getByText('Увійти за допомогою email'));
        await user.type(screen.getByLabelText('Електронна пошта'), 'ivan@zavod.ua');
        await user.click(screen.getByRole('button', { name: 'Далі' }));

        await waitFor(() =>
            expect(authApi.identify).toHaveBeenCalledWith({
                contact: 'ivan@zavod.ua',
                session_id: null,
            }),
        );
    });

    it('sends the scanned code along, because a worker link depends on it', async () => {
        const user = userEvent.setup();
        answersTelegram(null);
        renderLogin({ sessionId: 'qr-77' });

        await user.type(screen.getByLabelText('Номер телефону'), '501112233');
        await user.click(screen.getByRole('button', { name: 'Далі' }));

        await waitFor(() =>
            expect(authApi.identify).toHaveBeenCalledWith({
                contact: '+380501112233',
                session_id: 'qr-77',
            }),
        );
    });
});

describe('UnifiedLogin bot link', () => {
    it('carries the ticket when the server issued one', async () => {
        const user = userEvent.setup();
        answersTelegram('tkt-9');
        renderLogin({ sessionId: 'qr-77' });

        await user.type(screen.getByLabelText('Номер телефону'), '501112233');
        await user.click(screen.getByRole('button', { name: 'Далі' }));

        const link = await screen.findByText('Відкрити Telegram-бота');
        expect(link.closest('a')).toHaveAttribute(
            'href',
            'https://t.me/prometeya_auth_Bot?start=lnk_tkt-9',
        );
    });

    it('is the plain bot link when there is none, so the screen gives nothing away', async () => {
        const user = userEvent.setup();
        answersTelegram(null);
        renderLogin();

        await user.type(screen.getByLabelText('Номер телефону'), '501112233');
        await user.click(screen.getByRole('button', { name: 'Далі' }));

        const link = await screen.findByText('Відкрити Telegram-бота');
        expect(link.closest('a')).toHaveAttribute('href', 'https://t.me/prometeya_auth_Bot');
    });
});
