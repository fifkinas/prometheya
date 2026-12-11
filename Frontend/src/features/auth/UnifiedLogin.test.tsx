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

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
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
    // The door from home («СК-45») asks the query client on success.
    const queryClient = new QueryClient();
    return render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <UnifiedLogin
                    hasQrSession={false}
                    sessionId={null}
                    onWorkerLogin={vi.fn()}
                    onManagementLogin={vi.fn()}
                    isSubmitting={false}
                    {...over}
                />
            </ToastProvider>
        </QueryClientProvider>,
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
 * «СК-54» (P-187.4): one road for every password account, so `promoted`
 * always comes with a ticket and the first-password form. The hall branch
 * (`promoted` with no ticket, sent through the worker door at a table) is gone.
 *
 * D25 (P-187 web map): `promoted` with no ticket and no scanned code set the
 * step to PROMOTED, whose render needs a ticket, so the CONTACT form came back
 * with no word at all. Reproduced first, then mended: such an answer (an older
 * server) lands on the uniform screen, which says what to do.
 */
describe('UnifiedLogin promoted', () => {
    it('D25: promoted with no ticket and no scanned code is not a silent form', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.identify).mockResolvedValue({
            status: 'success',
            outcome: 'promoted',
            login_ticket: null,
            telegram_ticket: null,
            role_label: 'Старший зварник',
            password_reset: false,
        });
        renderLogin({ hasQrSession: false });

        await identify(user);

        expect(await screen.findByText('Потрібен код з екрана столу')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Далі' })).not.toBeInTheDocument();
    });

    it('never sends a promoted number through the worker door, even with a code scanned', async () => {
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

        expect(await screen.findByText('Потрібен код з екрана столу')).toBeInTheDocument();
        expect(onWorkerLogin).not.toHaveBeenCalled();
    });

    it('keeps the person on the first-password form when a ticket comes back', async () => {
        const user = userEvent.setup();
        answersPromoted(false);
        const onWorkerLogin = vi.fn();
        renderLogin({ hasQrSession: true, sessionId: 'qr-13', onWorkerLogin });

        await identify(user);

        expect(await screen.findByLabelText('Новий пароль')).toBeInTheDocument();
        expect(screen.getByLabelText('Код від керівника')).toBeInTheDocument();
        expect(onWorkerLogin).not.toHaveBeenCalled();
    });
});

describe('UnifiedLogin worker screen', () => {
    it('has no bot link: a worker connects Telegram in the cabinet', async () => {
        // «СК-32», F5: following the link bound a chat to the account, and all this
        // screen knows about its reader is a phone number and a photo of a code.
        const user = userEvent.setup();
        answersTelegram(null);
        renderLogin({ sessionId: 'qr-77' });

        await user.type(screen.getByLabelText('Номер телефону'), '501112233');
        await user.click(screen.getByRole('button', { name: 'Далі' }));

        expect(await screen.findByText('Потрібен код з екрана столу')).toBeInTheDocument();
        // «СК-55», E9: the one link is the help, which binds nothing.
        expect(screen.getAllByRole('link').map((link) => link.getAttribute('href'))).toEqual([
            '/help',
        ]);
        expect(screen.getByRole('link', { name: 'Не входить - що робити?' })).toBeInTheDocument();
    });

    it('gives an office person without a password the keeper step, for any number (D1, D22)', async () => {
        // «СК-54» (P-187.4): the same paragraph for a worker, a stranger and a
        // password account outside its hour, so it discloses nothing.
        const user = userEvent.setup();
        answersTelegram(null);
        renderLogin();

        await identify(user);

        expect(await screen.findByTestId('office-without-password')).toHaveTextContent(
            'Працюєте в офісі й входите за паролем? Перевірте номер. Якщо він правильний, пароля зараз немає: керівник зміни або директор відкриє вам вікно для нового пароля і прочитає код. Вхід з дому за паролем - лише для працівників цеху.',
        );
    });
});

describe('UnifiedLogin number the worker door could not find («СК-55», E4)', () => {
    const SENTENCE =
        'Сайт не знайшов цей номер. Перевірте цифри. Якщо все правильно - зверніться до бригадира або у відділ кадрів.';

    it('keeps the line under the field until the number changes', async () => {
        const user = userEvent.setup();
        const onNumberEdit = vi.fn();
        renderLogin({ numberRefusal: SENTENCE, onNumberEdit });

        expect(screen.getByRole('alert')).toHaveTextContent(SENTENCE);
        expect(onNumberEdit).not.toHaveBeenCalled();

        await user.type(screen.getByLabelText('Номер телефону'), '5');
        expect(onNumberEdit).toHaveBeenCalled();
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
        await user.type(screen.getByLabelText('Код від керівника'), '123 456');
        await user.type(screen.getByLabelText('Новий пароль'), 'мій-пароль');
        await user.type(screen.getByLabelText('Повторіть пароль'), 'мій-пароль');
        await user.click(screen.getByRole('button', { name: 'Зберегти пароль' }));

        await waitFor(() =>
            expect(authApi.setFirstPassword).toHaveBeenCalledWith({
                ticket: 'tkt-promoted',
                password: 'мій-пароль',
                code: '123456',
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
        await user.type(screen.getByLabelText('Код від керівника'), '123 456');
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
        await user.type(screen.getByLabelText('Код від керівника'), '123 456');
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
        await user.type(screen.getByLabelText('Код від керівника'), '123456');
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

/**
 * «СК-45», D6: the `telegram` answer — the one a worker and a stranger share —
 * gains the door from home only while the plant's switch is on, and the
 * switch is all that decides it.
 */
describe('UnifiedLogin door from home', () => {
    it('offers no door from home while the plant switch is off', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.identify).mockResolvedValue({
            status: 'success',
            outcome: 'telegram',
            login_ticket: null,
            telegram_ticket: null,
            role_label: null,
            password_reset: false,
            home_login: false,
        });
        renderLogin();

        await identify(user);

        expect(await screen.findByText('Потрібен код з екрана столу')).toBeInTheDocument();
        expect(screen.queryByText('Увійти з дому за паролем')).not.toBeInTheDocument();
    });

    it('with the switch on keeps the QR instruction and leads to the password form', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.identify).mockResolvedValue({
            status: 'success',
            outcome: 'telegram',
            login_ticket: null,
            telegram_ticket: null,
            role_label: null,
            password_reset: false,
            home_login: true,
        });
        renderLogin();

        await identify(user);
        expect(await screen.findByText('Потрібен код з екрана столу')).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Увійти з дому за паролем' }));

        expect(screen.getByRole('heading', { name: 'Вхід з дому' })).toBeInTheDocument();
        expect(screen.getByText('+380501112233')).toBeInTheDocument();
        expect(screen.getByLabelText('Пароль для входу з дому')).toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: 'Назад' }));
        expect(screen.getByText('Потрібен код з екрана столу')).toBeInTheDocument();
    });

    it('says the server sentence about an ended home session above the field', () => {
        renderLogin({ homeNotice: 'Вхід з дому закінчився. Увійдіть ще раз.' });

        expect(screen.getByRole('status')).toHaveTextContent(
            'Вхід з дому закінчився. Увійдіть ще раз.',
        );
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });
});
