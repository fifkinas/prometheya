import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { renderHook, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { foremanApi } from '@/api/foreman.api';
import { useManagementSession } from './useManagementSession';

const navigateMock = vi.fn();
vi.mock('react-router-dom', async (importOriginal) => {
    const actual = await importOriginal<typeof import('react-router-dom')>();
    return { ...actual, useNavigate: () => navigateMock };
});

vi.mock('@/api/foreman.api', () => ({
    foremanApi: { checkSession: vi.fn() },
}));

function renderSession(requiredPermission?: string) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <MemoryRouter>
            <QueryClientProvider client={queryClient}>
                <ToastProvider>
                    <ConfirmProvider>{children}</ConfirmProvider>
                </ToastProvider>
            </QueryClientProvider>
        </MemoryRouter>
    );
    return renderHook(() => useManagementSession(requiredPermission), { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('useManagementSession', () => {
    it('passes a session holding the required permission through', async () => {
        vi.mocked(foremanApi.checkSession).mockResolvedValue({
            status: 'success',
            worker_id: 'D001',
            role: 'super_admin',
            permissions: ['access_control_panel', 'manage_system'],
        });

        const { result } = renderSession('access_control_panel');

        await waitFor(() => expect(result.current.isReady).toBe(true));
        expect(result.current.workerId).toBe('D001');
        expect(result.current.permissions).toContain('manage_system');
        expect(navigateMock).not.toHaveBeenCalled();
    });

    it('rejects an authenticated session lacking the permission', async () => {
        vi.mocked(foremanApi.checkSession).mockResolvedValue({
            status: 'success',
            worker_id: 'F001',
            role: 'sub_admin',
            permissions: ['view_own_logs'],
        });

        const { result } = renderSession('access_control_panel');

        await waitFor(() => expect(navigateMock).toHaveBeenCalledWith('/'));
        expect(result.current.isReady).toBe(false);
        expect(await screen.findByText('Недостатньо прав')).toBeInTheDocument();
    });

    it('redirects home when the session check itself fails', async () => {
        vi.mocked(foremanApi.checkSession).mockRejectedValue(new Error('network down'));

        renderSession();

        await waitFor(() => expect(navigateMock).toHaveBeenCalledWith('/'));
        expect(await screen.findByText("Помилка зв'язку з сервером")).toBeInTheDocument();
    });

    // The panel's «Друк» tab reads this and nothing else to decide whether to
    // offer a list of people. It was not on the hook at all, so the tab fell
    // back to the closed default and refused the programmer («Р-1»).
    it("carries the server's print reach", async () => {
        vi.mocked(foremanApi.checkSession).mockResolvedValue({
            status: 'success',
            worker_id: 'P001',
            role: 'programmer',
            permissions: ['access_control_panel', 'print_labels', 'print_for_others'],
            print_for: 'plant',
        });

        const { result } = renderSession('access_control_panel');

        await waitFor(() => expect(result.current.isReady).toBe(true));
        expect(result.current.printFor).toBe('plant');
    });

    // «У-1»: the order partner's panel cannot read the roster, so his name and
    // the fact that he is not staff come from the session itself.
    it('carries the name and the outside-partner flag', async () => {
        vi.mocked(foremanApi.checkSession).mockResolvedValue({
            status: 'success',
            worker_id: '00412',
            role: 'post_31',
            full_name: 'Партнер Із Дніпра',
            is_external: true,
            permissions: ['access_control_panel', 'manage_orders'],
        });

        const { result } = renderSession('access_control_panel');

        await waitFor(() => expect(result.current.isReady).toBe(true));
        expect(result.current.fullName).toBe('Партнер Із Дніпра');
        expect(result.current.isExternal).toBe(true);
    });

    it('reads a server that does not say «external» as staff', async () => {
        vi.mocked(foremanApi.checkSession).mockResolvedValue({
            status: 'success',
            worker_id: 'F001',
            role: 'sub_admin',
            permissions: ['access_control_panel'],
        });

        const { result } = renderSession('access_control_panel');

        await waitFor(() => expect(result.current.isReady).toBe(true));
        expect(result.current.isExternal).toBe(false);
    });

    it('reads a server that does not answer it as «nobody»', async () => {
        vi.mocked(foremanApi.checkSession).mockResolvedValue({
            status: 'success',
            worker_id: 'F001',
            role: 'sub_admin',
            permissions: ['access_control_panel'],
        });

        const { result } = renderSession('access_control_panel');

        await waitFor(() => expect(result.current.isReady).toBe(true));
        expect(result.current.printFor).toBe('nobody');
    });
});
