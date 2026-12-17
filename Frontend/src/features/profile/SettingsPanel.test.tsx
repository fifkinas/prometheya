import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { authApi } from '@/api/authService';
import { ApiError } from '@/api/client';
import { foremanApi } from '@/api/foreman.api';
import { ToastProvider } from '@/components/ui';
import SettingsPanel from './SettingsPanel';

vi.mock('@/api/authService', () => ({
    authApi: {
        updateUiSettings: vi.fn(),
        getMyStationPin: vi.fn(),
        setMyStationPin: vi.fn(),
        getProfile: vi.fn(),
    },
}));
vi.mock('@/api/foreman.api', () => ({ foremanApi: { checkSession: vi.fn(), changePin: vi.fn() } }));

function renderPanel() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>{children}</ToastProvider>
        </QueryClientProvider>
    );
    render(<SettingsPanel />, { wrapper });
    return queryClient;
}

const session = (showTint: boolean) => ({
    status: 'success',
    worker_id: '027',
    full_name: 'Погорєлов Сергій',
    role: 'super_admin',
    permissions: ['access_control_panel'],
    ui_settings: { show_employment_tint: showTint, show_present: true, show_absent: true },
});

beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    vi.mocked(foremanApi.checkSession).mockResolvedValue(session(true));
    vi.mocked(authApi.updateUiSettings).mockResolvedValue({
        show_employment_tint: false,
        show_present: true,
        show_absent: true,
    });
    vi.mocked(authApi.getMyStationPin).mockResolvedValue({ is_set: false, set_at: null });
    vi.mocked(authApi.setMyStationPin).mockResolvedValue({
        is_set: true,
        set_at: '2026-09-11T06:00:00Z',
    });
    vi.mocked(authApi.getProfile).mockResolvedValue(profile(true));
});

const profile = (passwordLogin: boolean) => ({
    full_name: 'Погорєлов Сергій',
    unique_code: '027',
    specialization: 'director',
    phone: null,
    email: null,
    editable: ['phone', 'email'],
    password_login: passwordLogin,
});

/**
 * «Налаштування», the tab the owner asked for on 29.08.2026. The one thing
 * these tests are really about is which side of the wire each setting lives on
 * — the pair is deliberately split, and the screen says so.
 */
describe('the settings tab', () => {
    it('draws the switch from the account rather than from this browser', async () => {
        vi.mocked(foremanApi.checkSession).mockResolvedValue(session(false));
        renderPanel();

        const toggle = await screen.findByRole('switch', { name: /Підсвічувати оформлення/ });
        // It starts on — that is what every screen assumes until the server
        // answers — and lands on this account's own answer. In the panel the
        // session is already in cache by the time this modal opens, so the
        // switch is drawn once; here the query starts cold.
        await waitFor(() => expect(toggle).not.toBeChecked());
        // Nothing was read out of localStorage to get there, which is the
        // whole difference from the rates this batch's predecessor moved.
        expect(localStorage.length).toBe(0);
    });

    it('sends the new answer to the server and says which way it went', async () => {
        const user = userEvent.setup();
        renderPanel();

        await user.click(await screen.findByRole('switch', { name: /Підсвічувати оформлення/ }));

        await waitFor(() =>
            expect(authApi.updateUiSettings).toHaveBeenCalledWith({
                show_employment_tint: false,
            }),
        );
        // Invariant 29, and «Success!» would be no answer at all: the toast
        // names the setting and the direction it moved.
        expect(await screen.findByText('Підсвічування оформлення вимкнено')).toBeInTheDocument();
    });

    it('re-reads the session so the roster behind the modal loses its wash', async () => {
        const user = userEvent.setup();
        renderPanel();

        await user.click(await screen.findByRole('switch', { name: /Підсвічувати оформлення/ }));

        // The session answer IS where every screen reads the setting from, so
        // invalidating it is what actually repaints the board.
        await waitFor(() => expect(foremanApi.checkSession).toHaveBeenCalledTimes(2));
    });

    it('keeps the switch where the server left it when the save is refused', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.updateUiSettings).mockRejectedValue(new Error('Сервер недоступний'));
        renderPanel();

        const toggle = await screen.findByRole('switch', { name: /Підсвічувати оформлення/ });
        await user.click(toggle);

        expect(await screen.findByText('Сервер недоступний')).toBeInTheDocument();
        expect(toggle).toBeChecked();
    });

    it('says which setting follows the account and which stays in this browser', async () => {
        renderPanel();

        expect(await screen.findByRole('radiogroup', { name: 'Тема оформлення' })).toBeVisible();
        expect(
            screen.getByText('Зберігається в цьому браузері - на планшеті в цеху може бути інша.'),
        ).toBeInTheDocument();
        expect(
            screen.getByText(
                "Зберігається для вашого акаунта - так само на будь-якому комп'ютері.",
            ),
        ).toBeInTheDocument();
    });
});

/** «З-5b»: the digits this person types at a station, set on their own account. */
describe('the table PIN', () => {
    it('sets it, names what was saved, and never shows the digits back', async () => {
        const user = userEvent.setup();
        renderPanel();

        expect(await screen.findByText('Пароль для столу не задано.')).toBeInTheDocument();
        await user.type(screen.getByLabelText('Пароль для столу'), '4821');
        await user.click(screen.getByRole('button', { name: 'Задати пароль для столу' }));

        await waitFor(() => expect(authApi.setMyStationPin).toHaveBeenCalledWith('4821'));
        expect(await screen.findByText('Пароль для входу за столом збережено')).toBeInTheDocument();
        expect(screen.getByText('Пароль для столу задано 11.09.2026.')).toBeInTheDocument();
        expect(screen.getByLabelText('Новий пароль для столу')).toHaveValue('');
    });

    it('keeps the save shut until there are 4 to 6 digits, and takes digits only', async () => {
        const user = userEvent.setup();
        renderPanel();

        const field = await screen.findByLabelText('Пароль для столу');
        await user.type(field, '12a');

        expect(field).toHaveValue('12');
        expect(field).toHaveAttribute('inputmode', 'numeric');
        expect(screen.getByRole('button', { name: 'Задати пароль для столу' })).toBeDisabled();
    });

    it('clears it', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getMyStationPin).mockResolvedValue({
            is_set: true,
            set_at: '2026-09-03T07:00:00Z',
        });
        vi.mocked(authApi.setMyStationPin).mockResolvedValue({ is_set: false, set_at: null });
        renderPanel();

        await user.click(await screen.findByRole('button', { name: 'Прибрати пароль для столу' }));

        await waitFor(() => expect(authApi.setMyStationPin).toHaveBeenCalledWith(null));
        expect(await screen.findByText('Пароль для входу за столом прибрано')).toBeInTheDocument();
    });

    it('shows the server sentence when a save is refused', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.setMyStationPin).mockRejectedValue(
            new ApiError(422, { detail: 'Пароль для столу - від 4 до 6 цифр.' }),
        );
        renderPanel();

        await user.type(await screen.findByLabelText('Пароль для столу'), '4821');
        await user.click(screen.getByRole('button', { name: 'Задати пароль для столу' }));

        expect(await screen.findByText('Пароль для столу - від 4 до 6 цифр.')).toBeInTheDocument();
    });
});

/**
 * «Р-10», the owner, 20.09.2026: the route to change your own password has
 * existed since 28.08.2026 and only the forced-change curtain reached it. The
 * card is drawn from the server's own answer, because this modal opens in the
 * worker cabinet too.
 */
describe('the password card', () => {
    it('is drawn for an account that signs in with a password', async () => {
        renderPanel();

        expect(
            await screen.findByRole('heading', { name: 'Пароль для входу' }),
        ).toBeInTheDocument();
    });

    it('is absent for a worker who signs in by QR', async () => {
        vi.mocked(authApi.getProfile).mockResolvedValue(profile(false));
        renderPanel();

        // Waited for something that IS drawn, so the absence below is read
        // after the panel has settled rather than before it has rendered.
        await screen.findByRole('switch', { name: /Підсвічувати оформлення/ });
        expect(screen.queryByRole('heading', { name: 'Пароль для входу' })).not.toBeInTheDocument();
    });
});
