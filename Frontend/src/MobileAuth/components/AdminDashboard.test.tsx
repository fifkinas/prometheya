import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AdminDashboard } from './AdminDashboard';
import { authApi } from '@/api/authService';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

/**
 * The plant-wide landing draws «Мій бейдж» on the server's flag («Т-11», P-75).
 *
 * Every builtin bundle that lands here is management, so the button is absent
 * for all of them today; a director-made bundle that leads the whole plant
 * without the management flag reads `phone_badge: true`, and without the
 * button that flag would be a silent no-op.
 */

vi.mock('@/api/authService', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/authService')>();
    return { ...actual, authApi: { ...actual.authApi, getProfile: vi.fn() } };
});

vi.mock('@/features/staff/api/staffQueries', () => ({
    useStaffQuery: () => ({ data: [], isLoading: false }),
}));

vi.mock('@/api/staff.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/staff.api')>();
    return {
        ...actual,
        staffApi: { ...actual.staffApi, getSpecializations: vi.fn().mockResolvedValue([]) },
    };
});

vi.mock('@/features/auth/hooks/useLogout', () => ({ useLogout: () => vi.fn() }));

vi.mock('@/MobileAuth/components/MyBadge', () => ({
    MyBadge: ({ name, onClose }: { name: string; onClose: () => void }) => (
        <button onClick={onClose}>badge-card-stub {name}</button>
    ),
}));

const PROFILE = {
    full_name: 'Тест Керівник',
    unique_code: '007',
    specialization: null,
    phone: null,
    email: null,
    editable: [],
};
const BUTTON = { name: 'Мій бейдж' };
// A plant-wide post bundle, the shape P-75 names: «веде всіх» without the management flag.
const POST_BUNDLE = 'post_12';

function renderLanding() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>
                    <MemoryRouter>
                        <AdminDashboard
                            workerName="Тест Керівник"
                            workerNumber="007"
                            role={POST_BUNDLE}
                            roleLabel="Старший бригадир"
                            onPrintClick={vi.fn()}
                        />
                    </MemoryRouter>
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>,
    );
}

describe('AdminDashboard «Мій бейдж»', () => {
    afterEach(() => {
        vi.mocked(authApi.getProfile).mockReset();
    });

    it('draws the button when the server says this person has a badge on the phone', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.getProfile).mockResolvedValue({ ...PROFILE, phone_badge: true });
        renderLanding();

        await user.click(await screen.findByRole('button', BUTTON));

        expect(screen.getByText('badge-card-stub Тест Керівник')).toBeInTheDocument();
    });

    it('draws nothing when the server says the account has none', async () => {
        vi.mocked(authApi.getProfile).mockResolvedValue({ ...PROFILE, phone_badge: false });
        renderLanding();

        await waitFor(() => expect(authApi.getProfile).toHaveBeenCalled());
        await waitFor(() => expect(screen.getByText('Тест Керівник')).toBeInTheDocument());
        await act(async () => {});
        expect(screen.queryByRole('button', BUTTON)).toBeNull();
    });
});
