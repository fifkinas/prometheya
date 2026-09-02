import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { authApi } from '@/api/authService';
import { foremanApi } from '@/api/foreman.api';
import { ToastProvider } from '@/components/ui';
import SettingsPanel from './SettingsPanel';

vi.mock('@/api/authService', () => ({ authApi: { updateUiSettings: vi.fn() } }));
vi.mock('@/api/foreman.api', () => ({ foremanApi: { checkSession: vi.fn() } }));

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
    ui_settings: { show_employment_tint: showTint },
});

beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    vi.mocked(foremanApi.checkSession).mockResolvedValue(session(true));
    vi.mocked(authApi.updateUiSettings).mockResolvedValue({ show_employment_tint: false });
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
            screen.getByText('Зберігається в цьому браузері — на планшеті в цеху може бути інша.'),
        ).toBeInTheDocument();
        expect(
            screen.getByText(
                "Зберігається для вашого акаунта — так само на будь-якому комп'ютері.",
            ),
        ).toBeInTheDocument();
    });
});
