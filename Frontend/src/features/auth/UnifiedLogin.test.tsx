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
    authApi: { identify: vi.fn(), setFirstPassword: vi.fn() },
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
        password_reset: false,
    });
}

function answersPromoted(wasReset: boolean) {
    vi.mocked(authApi.identify).mockResolvedValue({
        status: 'success',
        outcome: 'promoted',
        login_ticket: 'tkt-promoted',
        telegram_ticket: null,
        role_label: 'HR-Менеджер',
        password_reset: wasReset,
    });
}

/** Type a phone number and press «Далі» — the start of every road here. */
async function identify(user: ReturnType<typeof userEvent.setup>) {
    await user.type(screen.getByLabelText('Номер телефону'), '501112233');
    await user.click(screen.getByRole('button', { name: 'Далі' }));
}

beforeEach(() => {
    vi.mocked(authApi.identify).mockReset();
    vi.mocked(authApi.setFirstPassword).mockReset();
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

/**
 * «Х-4» (08.10.2026): a plant worker promoted onto a password post, at the
 * tablet with its code scanned. The server issues no ticket — the hour is the
 * outside partner's door alone — and the worker's own door lets them in, after
 * which the promotion screen asks for the password.
 */
describe('UnifiedLogin promoted at the tablet', () => {
    it('goes through the worker door when no ticket comes back', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.identify).mockResolvedValue({
            status: 'success',
            outcome: 'promoted',
            login_ticket: null,
            telegram_ticket: null,
            role_label: 'Старший зварник',
            password_reset: false,
        });
        const onWorkerLogin = vi.fn();
        renderLogin({ hasQrSession: true, sessionId: 'qr-12', onWorkerLogin });

        await identify(user);

        await waitFor(() => expect(onWorkerLogin).toHaveBeenCalledWith('+380501112233'));
        expect(screen.queryByLabelText('Новий пароль')).not.toBeInTheDocument();
    });

    it('keeps the partner on the first-password screen when a ticket comes back', async () => {
        const user = userEvent.setup();
        answersPromoted(false);
        const onWorkerLogin = vi.fn();
        renderLogin({ hasQrSession: true, sessionId: 'qr-13', onWorkerLogin });

        await identify(user);

        expect(await screen.findByLabelText('Новий пароль')).toBeInTheDocument();
        expect(onWorkerLogin).not.toHaveBeenCalled();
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

/**
 * What a promotion looks like from the promoted person's side.
 *
 * This screen used to be a plaque: four numbered steps, the first of which was
 * «керівник видасть вам тимчасовий пароль». The owner threw the whole idea out
 * on 28.08.2026 — the person is standing at the login form already, and the
 * only thing between them and their account is a password they can invent
 * themselves. So the plaque is a form, and the four steps are two.
 */
describe('UnifiedLogin first password', () => {
    it('sends the ticket and the chosen password, then offers the bot', async () => {
        const user = userEvent.setup();
        answersPromoted(false);
        vi.mocked(authApi.setFirstPassword).mockResolvedValue({ status: 'success' });
        renderLogin();
        await identify(user);

        expect(await screen.findByText('Вас підвищено')).toBeInTheDocument();
        await user.type(screen.getByLabelText('Новий пароль'), 'мій-пароль');
        await user.type(screen.getByLabelText('Повторіть пароль'), 'мій-пароль');
        await user.click(screen.getByRole('button', { name: 'Зберегти пароль' }));

        await waitFor(() =>
            expect(authApi.setFirstPassword).toHaveBeenCalledWith({
                ticket: 'tkt-promoted',
                password: 'мій-пароль',
            }),
        );
        // The account is not signed in yet — Telegram is still owed — so the
        // bot is where this screen points. Its FRONT door, with no `lnk_`
        // payload on it: see the next test for why that matters.
        const link = await screen.findByText('Відкрити Telegram-бота');
        expect(link.closest('a')).toHaveAttribute('href', 'https://t.me/prometeya_auth_Bot');
    });

    it('never hands the binding link to whoever just set the password', async () => {
        // The defect this pins is not on screen, it is in the sequence. The
        // route knows one thing about its caller: they held a ticket minted for
        // a phone number. If that was not the number's owner, a deep link here
        // would bind the stranger's chat to the account — password and second
        // factor collected at one form. So the deep link is gone from this leg
        // entirely, and the bot asks for a payroll number the owner knows.
        const user = userEvent.setup();
        answersPromoted(false);
        vi.mocked(authApi.setFirstPassword).mockResolvedValue({ status: 'success' });
        renderLogin();
        await identify(user);

        await screen.findByText('Вас підвищено');
        await user.type(screen.getByLabelText('Новий пароль'), 'мій-пароль');
        await user.type(screen.getByLabelText('Повторіть пароль'), 'мій-пароль');
        await user.click(screen.getByRole('button', { name: 'Зберегти пароль' }));

        const link = await screen.findByText('Відкрити Telegram-бота');
        expect(link.closest('a')?.getAttribute('href')).not.toContain('start=');
        // And the screen says what the bot will ask, so the question is not a
        // surprise the person reads as a broken link.
        expect(screen.getByText(/табельний номер/)).toBeInTheDocument();
    });

    it('names a reset as a reset, because the two empty states are not the same', async () => {
        const user = userEvent.setup();
        answersPromoted(true);
        renderLogin();

        await identify(user);

        expect(await screen.findByText('Пароль скинуто')).toBeInTheDocument();
        expect(screen.getByText(/Керівництво скинуло ваш пароль/)).toBeInTheDocument();
    });

    it('does not send a password the person mistyped the second time', async () => {
        const user = userEvent.setup();
        answersPromoted(false);
        renderLogin();
        await identify(user);

        await screen.findByText('Вас підвищено');
        await user.type(screen.getByLabelText('Новий пароль'), 'мій-пароль');
        await user.type(screen.getByLabelText('Повторіть пароль'), 'мій-паролю');
        await user.click(screen.getByRole('button', { name: 'Зберегти пароль' }));

        expect(await screen.findByText('Паролі не збігаються')).toBeInTheDocument();
        expect(authApi.setFirstPassword).not.toHaveBeenCalled();
    });

    it('refuses a first password under eight characters with the server’s sentence', async () => {
        const user = userEvent.setup();
        answersPromoted(false);
        renderLogin();
        await identify(user);

        await screen.findByText('Вас підвищено');
        await user.type(screen.getByLabelText('Новий пароль'), '1234567');
        await user.type(screen.getByLabelText('Повторіть пароль'), '1234567');
        await user.click(screen.getByRole('button', { name: 'Зберегти пароль' }));

        expect(
            await screen.findByText('Пароль має містити щонайменше 8 символів.'),
        ).toBeInTheDocument();
        expect(authApi.setFirstPassword).not.toHaveBeenCalled();
    });

    it('says nothing about a director having to issue anything', async () => {
        const user = userEvent.setup();
        answersPromoted(false);
        renderLogin();

        await identify(user);

        await screen.findByText('Вас підвищено');
        expect(screen.queryByText(/тимчасовий/i)).not.toBeInTheDocument();
    });
});
