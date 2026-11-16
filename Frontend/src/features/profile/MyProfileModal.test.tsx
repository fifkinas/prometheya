import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import MyProfileModal from './MyProfileModal';
import { authApi, type Device, type MyProfile } from '@/api/authService';
import { ApiError, NetworkError } from '@/api/client';
import { foremanApi } from '@/api/foreman.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

vi.mock('@/api/authService', () => ({
    authApi: {
        getProfile: vi.fn(),
        getTelegramLink: vi.fn(),
        updateProfile: vi.fn(),
        updateUiSettings: vi.fn(),
        getDevices: vi.fn(),
        getPhones: vi.fn(),
        endDevice: vi.fn(),
        endOtherDevices: vi.fn(),
        logout: vi.fn(),
        // «Налаштування» carries the table-PIN block since batch «З».
        getMyStationPin: vi.fn(),
        setMyStationPin: vi.fn(),
    },
}));
// «Налаштування» reads the session answer for the switches it draws. Mocked
// here so opening that tab does not reach for the network — SettingsPanel's own
// file is where the switch behaviour is pinned.
vi.mock('@/api/foreman.api', () => ({ foremanApi: { checkSession: vi.fn() } }));
// «Вхід з дому» («СК-45») sits under the Telegram block; its own file pins it.
// Here it draws a sentence and nothing that could be mistaken for the modal's.
vi.mock('@/api/home.api', () => ({
    homeApi: {
        blockState: vi.fn().mockResolvedValue({
            status: 'success',
            available: false,
            enabled: false,
            set_at: null,
            reason: 'Вхід з дому зараз вимкнено на заводі',
            sessions: [],
        }),
    },
}));

const PROFILE: MyProfile = {
    full_name: 'Погорєлов Сергій',
    unique_code: '027',
    specialization: 'solderer',
    phone: '0501112200',
    email: 'serhii@example.com',
    editable: ['phone', 'email'],
};

const device = (over: Partial<Device>): Device => ({
    id: 1,
    device: 'Chrome на Windows',
    ip: '192.168.0.55',
    created_at: '2026-08-26T07:02:00+03:00',
    last_seen_at: '2026-08-26T14:20:00+03:00',
    is_live: true,
    is_current: false,
    ended_at: null,
    ended_reason: null,
    ...over,
});

function renderModal(onClose = vi.fn()) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>
                    <MemoryRouter initialEntries={['/control-panel']}>
                        <Routes>
                            <Route
                                path="/control-panel"
                                element={<MyProfileModal onClose={onClose} />}
                            />
                            <Route path="/" element={<div>login-page</div>} />
                        </Routes>
                    </MemoryRouter>
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>,
    );
    return { onClose };
}

/** The confirm dialog's own buttons — the modal behind it has buttons too. */
async function confirmDialog() {
    const dialogs = await screen.findAllByRole('dialog');
    return within(dialogs[dialogs.length - 1]!);
}

async function openDevicesTab(user: ReturnType<typeof userEvent.setup>) {
    await user.click(screen.getByRole('tab', { name: 'Пристрої' }));
}

beforeEach(() => {
    vi.clearAllMocks();
    // «Завершені сеанси» remembers whether it was open, per browser — and one
    // localStorage outlives every test in this file, so a test that opens the
    // fold would leave the next one already expanded.
    localStorage.clear();
    vi.mocked(authApi.getProfile).mockResolvedValue(PROFILE);
    vi.mocked(authApi.getDevices).mockResolvedValue([]);
    vi.mocked(authApi.getPhones).mockResolvedValue({
        status: 'success',
        devices: [],
        requests: [],
        can_answer: false,
    });
    vi.mocked(authApi.getMyStationPin).mockResolvedValue({ is_set: false, set_at: null });
    vi.mocked(foremanApi.checkSession).mockResolvedValue({
        status: 'success',
        worker_id: '027',
        role: 'super_admin',
        permissions: [],
        ui_settings: { show_employment_tint: true, show_present: true, show_absent: true },
    });
});

describe('MyProfileModal', () => {
    it('shows the name and payroll number as text, with no field to change them', async () => {
        renderModal();

        expect(await screen.findByText('Погорєлов Сергій')).toBeInTheDocument();
        expect(screen.getByText('№ 027')).toBeInTheDocument();
        // The whole point of the screen: two editable fields and no third one.
        expect(screen.queryByLabelText(/Прізвище/)).not.toBeInTheDocument();
        expect(screen.queryByLabelText(/Табельний номер/)).not.toBeInTheDocument();
        expect(screen.getByLabelText('Телефон')).toBeInTheDocument();
    });

    /**
     * «Е5»: the code is an English slug and the Ukrainian belongs to the
     * dictionary, which this screen cannot read — «Мій профіль» opens on a
     * worker's own phone, and /admin/specializations answers a worker 403. The
     * server resolves the label and sends it beside the code.
     */
    it('prints the post the server named rather than the stored code', async () => {
        vi.mocked(authApi.getProfile).mockResolvedValue({
            ...PROFILE,
            specialization: 'motalnyk',
            specialization_label: 'Мотальник',
        });
        renderModal();

        expect(await screen.findByText('Мотальник')).toBeInTheDocument();
        expect(screen.queryByText('motalnyk')).not.toBeInTheDocument();
    });

    it('falls back to the shipped map when the answer carries no label', async () => {
        // A rolled-back server. The screen is one line poorer, not broken.
        renderModal();

        expect(await screen.findByText('Паяльник')).toBeInTheDocument();
    });

    it('sends only the field that changed', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.updateProfile).mockResolvedValue({ ...PROFILE, phone: '0509998877' });
        renderModal();

        const phone = await screen.findByLabelText('Телефон');
        await user.clear(phone);
        await user.type(phone, '0509998877');
        await user.click(screen.getByRole('button', { name: 'Зберегти' }));

        // Omitting the email is the whole contract: the server reads
        // model_fields_set, so a key sent as null would CLEAR the address.
        // The number goes out normalised, in the one shape the column is meant
        // to hold — the field is where «0509998877» becomes a dialable string,
        // not the database.
        await waitFor(() =>
            expect(authApi.updateProfile).toHaveBeenCalledWith({ phone: '+380509998877' }),
        );
    });

    it('keeps the dialog open and names the reason when the server refuses', async () => {
        const user = userEvent.setup();
        const { onClose } = renderModal();
        vi.mocked(authApi.updateProfile).mockRejectedValue(
            new Error('Цей телефон вже вказано у Петренко Іван'),
        );

        const phone = await screen.findByLabelText('Телефон');
        await user.clear(phone);
        await user.type(phone, '0507654321');
        await user.click(screen.getByRole('button', { name: 'Зберегти' }));

        expect(await screen.findByRole('alert')).toHaveTextContent('Петренко Іван');
        expect(onClose).not.toHaveBeenCalled();
    });

    it('marks the device the list is being read on, and says when a dead one ended', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getDevices).mockResolvedValue([
            device({ id: 1, is_current: true, device: 'Chrome на Windows' }),
            device({
                id: 2,
                device: 'Safari на iPhone',
                is_live: false,
                ended_at: '2026-08-25T14:20:00+03:00',
                ended_reason: 'Ви вийшли з цього пристрою',
            }),
        ]);
        renderModal();
        await openDevicesTab(user);

        expect(await screen.findByText('Цей пристрій')).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: /Завершені сеанси/ }));

        expect(await screen.findByText('Сеанс завершено')).toBeInTheDocument();
        expect(screen.getByText(/Ви вийшли з цього пристрою/)).toBeInTheDocument();
        // A dead row has nothing to end.
        expect(screen.getAllByRole('button', { name: /Завершити|Вийти тут/ })).toHaveLength(1);
    });

    it('keeps the finished sessions folded until somebody asks for them', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getDevices).mockResolvedValue([
            device({ id: 1, is_current: true, device: 'Chrome на Windows' }),
            device({ id: 2, device: 'Safari на iPhone', is_live: false }),
            device({ id: 3, device: 'Edge на Windows', is_live: false }),
        ]);
        renderModal();
        await openDevicesTab(user);

        // The device being read on is never behind the fold — it is the answer
        // to the question that brings anybody to this screen.
        expect(await screen.findByText('Цей пристрій')).toBeInTheDocument();
        expect(screen.getByText('Chrome на Windows')).toBeInTheDocument();
        expect(screen.queryByText('Safari на iPhone')).not.toBeInTheDocument();

        const fold = screen.getByRole('button', { name: /Завершені сеанси/ });
        // The count is on the fold itself: how much history there is, without
        // having to open it to find out.
        expect(fold).toHaveTextContent('2');

        await user.click(fold);

        expect(await screen.findByText('Safari на iPhone')).toBeInTheDocument();
        expect(screen.getByText('Edge на Windows')).toBeInTheDocument();
    });

    it('shows no fold at all when every session is still live', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getDevices).mockResolvedValue([
            device({ id: 1, is_current: true }),
            device({ id: 2, device: 'Safari на iPhone' }),
        ]);
        renderModal();
        await openDevicesTab(user);

        await screen.findByText('Цей пристрій');
        expect(screen.queryByRole('button', { name: /Завершені сеанси/ })).not.toBeInTheDocument();
    });

    it('asks before ending another device, then refetches the list', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getDevices).mockResolvedValue([
            device({ id: 1, is_current: true }),
            device({ id: 2, device: 'Safari на iPhone' }),
        ]);
        vi.mocked(authApi.endDevice).mockResolvedValue({ status: 'success', ended_self: false });
        renderModal();
        await openDevicesTab(user);

        const rows = await screen.findAllByRole('listitem');
        await user.click(within(rows[1]!).getByRole('button', { name: 'Завершити' }));
        await user.click((await confirmDialog()).getByRole('button', { name: 'Завершити' }));

        await waitFor(() => expect(authApi.endDevice).toHaveBeenCalledWith(2));
        await waitFor(() => expect(authApi.getDevices).toHaveBeenCalledTimes(2));
    });

    it('leaves the application when the device ended is the one being used', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getDevices).mockResolvedValue([device({ id: 1, is_current: true })]);
        // The server clears the cookie in this same response, so there is no
        // list left to re-render — staying on the screen would be a lie.
        vi.mocked(authApi.endDevice).mockResolvedValue({ status: 'success', ended_self: true });
        renderModal();
        await openDevicesTab(user);

        await user.click(await screen.findByRole('button', { name: 'Вийти тут' }));
        await user.click((await confirmDialog()).getByRole('button', { name: 'Завершити' }));

        expect(await screen.findByText('login-page')).toBeInTheDocument();
    });

    it("a list the server refused says the server's sentence and offers to read it again", async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getDevices).mockRejectedValue(
            new ApiError(500, { detail: 'Сервер не зміг прочитати сеанси' }),
        );
        renderModal();
        await openDevicesTab(user);

        expect(
            await screen.findByText(
                'Список пристроїв не завантажився: Сервер не зміг прочитати сеанси',
            ),
        ).toBeInTheDocument();
        expect(screen.queryByText(/Перевірте зв'язок/)).not.toBeInTheDocument();

        vi.mocked(authApi.getDevices).mockResolvedValue([device({ id: 1, is_current: true })]);
        await user.click(screen.getByRole('button', { name: 'Завантажити ще раз' }));
        expect(await screen.findByText('Цей пристрій')).toBeInTheDocument();
    });

    it("«Перевірте зв'язок» is kept for a list that got no answer at all", async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getDevices).mockRejectedValue(new NetworkError('Немає мережі'));
        renderModal();
        await openDevicesTab(user);

        expect(await screen.findByText(/Перевірте зв'язок/)).toBeInTheDocument();
    });

    it('the error box carries no tint behind its red text', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.updateProfile).mockRejectedValue(
            new ApiError(409, { detail: 'Такий телефон уже є' }),
        );
        renderModal();

        const phone = await screen.findByLabelText('Телефон');
        await user.clear(phone);
        await user.type(phone, '0507654321');
        await user.click(screen.getByRole('button', { name: 'Зберегти' }));

        const box = await screen.findByRole('alert');
        expect(box).toHaveTextContent('Такий телефон уже є');
        expect(box.className).toContain('text-danger');
        expect(box.className).toContain('border-danger/30');
        expect(box.className).not.toMatch(/\bbg-/);
    });

    it('carries a settings tab, which is how it reaches all three panels', async () => {
        // Batch «Д7». The owner asked for the settings screen in the foreman's
        // panel as well as the control panel; this modal is already mounted in
        // both, and in HR, so a tab here is all three at once.
        const user = userEvent.setup();
        renderModal();

        await user.click(screen.getByRole('tab', { name: 'Налаштування' }));

        expect(
            await screen.findByRole('switch', { name: /Підсвічувати оформлення/ }),
        ).toBeVisible();
        // The save button belongs to «Мої дані» and would be a second, wrong
        // way to leave this tab — the switch saves itself.
        expect(screen.queryByRole('button', { name: 'Зберегти' })).not.toBeInTheDocument();
    });

    it('offers «вийти з усіх інших» only when there is another live device', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getDevices).mockResolvedValue([
            device({ id: 1, is_current: true }),
            device({ id: 2, is_live: false, ended_at: '2026-08-25T14:20:00+03:00' }),
        ]);
        renderModal();
        await openDevicesTab(user);

        await screen.findByText('Цей пристрій');
        expect(
            screen.queryByRole('button', { name: 'Вийти з усіх інших пристроїв' }),
        ).not.toBeInTheDocument();
    });
});

describe('MyProfileModal Telegram', () => {
    it('hands out the bot link only after the button and says when it lapses', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getTelegramLink).mockResolvedValue({
            status: 'success',
            ticket: 'tkt-9',
        });
        renderModal();

        expect(await screen.findByText('Telegram не підключено.')).toBeInTheDocument();
        expect(screen.queryByRole('link', { name: 'Відкрити Telegram-бота' })).toBeNull();

        await user.click(screen.getByRole('button', { name: 'Підключити Telegram' }));

        expect(await screen.findByRole('link', { name: 'Відкрити Telegram-бота' })).toHaveAttribute(
            'href',
            'https://t.me/prometeya_auth_Bot?start=lnk_tkt-9',
        );
        expect(screen.getByText(/діє 10 хвилин/)).toBeInTheDocument();
    });

    it('says the server refusal under the button and shows no link', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getTelegramLink).mockRejectedValue(
            new Error('Спершу увійдіть біля столу'),
        );
        renderModal();

        await user.click(await screen.findByRole('button', { name: 'Підключити Telegram' }));

        expect(await screen.findByRole('alert')).toHaveTextContent('Спершу увійдіть біля столу');
        expect(screen.queryByRole('link', { name: 'Відкрити Telegram-бота' })).toBeNull();
    });

    it("a phone on its first 2 h reads the route's own sentence under the button", async () => {
        const user = userEvent.setup();
        const sentence =
            'Цей телефон довірений лише сьогодні — підключити Telegram можна через 2 години після входу';
        vi.mocked(authApi.getTelegramLink).mockRejectedValue(
            new ApiError(403, { detail: sentence }),
        );
        renderModal();

        await user.click(await screen.findByRole('button', { name: 'Підключити Telegram' }));

        expect(await screen.findByRole('alert')).toHaveTextContent(sentence);
        expect(screen.queryByRole('link', { name: 'Відкрити Telegram-бота' })).toBeNull();
    });

    it('says the chat went with the phone, in place of «не підключено»', async () => {
        vi.mocked(authApi.getProfile).mockResolvedValue({
            ...PROFILE,
            telegram_bound: false,
            telegram_lost_with_phone: true,
        });
        renderModal();

        expect(
            await screen.findByText("Telegram відв'язано разом із телефоном — підключіть знову"),
        ).toBeInTheDocument();
        expect(screen.queryByText('Telegram не підключено.')).toBeNull();
        expect(screen.getByRole('button', { name: 'Підключити Telegram' })).toBeInTheDocument();
    });

    it('tells a bound account the old chat will be asked', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getProfile).mockResolvedValue({ ...PROFILE, telegram_bound: true });
        vi.mocked(authApi.getTelegramLink).mockResolvedValue({
            status: 'success',
            ticket: 'tkt-9',
        });
        renderModal();

        expect(await screen.findByText('Telegram підключено.')).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Підключити інший Telegram' }));

        expect(await screen.findByText(/натиснуть «Так»/)).toBeInTheDocument();
    });

    it('is not offered to a password account, which binds at the bot', async () => {
        vi.mocked(authApi.getProfile).mockResolvedValue({ ...PROFILE, password_login: true });
        renderModal();

        await screen.findByLabelText('Телефон');
        expect(screen.queryByRole('button', { name: 'Підключити Telegram' })).toBeNull();
    });
});
