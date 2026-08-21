import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ToastProvider } from '@/components/ui';
import WorkerCardModal from './WorkerCardModal';
import { adminApi, type StaffMember } from '@/api/admin.api';
import { staffApi } from '@/api/staff.api';

vi.mock('@/api/admin.api', () => ({
    adminApi: {
        getWorkerContacts: vi.fn(),
        updateWorkerProfile: vi.fn(),
    },
}));
vi.mock('@/api/staff.api', () => ({
    staffApi: { getSpecializations: vi.fn() },
}));

const worker = {
    id: 7,
    full_name: 'Тестовий Працівник',
    unique_code: '007',
    specialization: 'solderer',
    system_role: 'worker',
    is_elite: false,
    is_hidden: false,
    is_hidden_from_status: false,
    hourly_rate: 90,
    rate_solder: 1.5,
    rate_weld: 2,
    rate_assemble: 2.5,
} as StaffMember;

const onClose = vi.fn();

function renderCard() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>{children}</ToastProvider>
        </QueryClientProvider>
    );
    return render(<WorkerCardModal worker={worker} onClose={onClose} />, { wrapper });
}

/** Wait for the contacts request to land, so the fields stop being disabled. */
async function contactsLoaded() {
    await waitFor(() => expect(screen.getByLabelText('Телефон')).not.toBeDisabled());
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(staffApi.getSpecializations).mockResolvedValue([
        { value: 'solderer', label: 'Паяльник' },
        { value: 'welder', label: 'Зварювальник' },
    ]);
    vi.mocked(adminApi.getWorkerContacts).mockResolvedValue({
        phone: '+380501112233',
        email: 'old@example.com',
    });
    vi.mocked(adminApi.updateWorkerProfile).mockResolvedValue({ status: 'success' });
});

describe('WorkerCardModal', () => {
    it('shows the stored contacts and sends the edited ones', async () => {
        renderCard();
        await contactsLoaded();

        expect(screen.getByLabelText('Телефон')).toHaveValue('+380501112233');
        expect(screen.getByLabelText('Пошта')).toHaveValue('old@example.com');
        expect(screen.getByLabelText('Табельний номер')).toHaveValue('007');

        await userEvent.clear(screen.getByLabelText('Табельний номер'));
        await userEvent.type(screen.getByLabelText('Табельний номер'), '042');
        await userEvent.clear(screen.getByLabelText('Пошта'));
        await userEvent.type(screen.getByLabelText('Пошта'), 'NEW@Example.com');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        expect(adminApi.updateWorkerProfile).toHaveBeenCalledWith(7, {
            specialization: 'solderer',
            hourly_rate: 90,
            rate_solder: 1.5,
            rate_weld: 2,
            rate_assemble: 2.5,
            unique_code: '042',
            // Lower-cased before it leaves: the column is case-sensitive, so
            // «NEW@…» and «new@…» would be two accounts on one mailbox.
            email: 'new@example.com',
        });
    });

    it('leaves an untouched contact out of the payload', async () => {
        renderCard();
        await contactsLoaded();

        await userEvent.clear(screen.getByLabelText('Табельний номер'));
        await userEvent.type(screen.getByLabelText('Табельний номер'), '042');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        const payload = vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1] ?? {};
        // Absent, not null: the server reads model_fields_set, and a null here
        // would wipe a phone number nobody asked it to touch.
        expect(payload).not.toHaveProperty('phone');
        expect(payload).not.toHaveProperty('email');
    });

    it('sends an emptied contact as null', async () => {
        renderCard();
        await contactsLoaded();

        await userEvent.clear(screen.getByLabelText('Телефон'));
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        const payload = vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1] ?? {};
        expect(payload).toMatchObject({ phone: null });
    });

    it('sends a start date, and sends null to cancel one', async () => {
        renderCard();
        await contactsLoaded();

        await userEvent.type(screen.getByLabelText('Дата виходу'), '2026-09-01');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        expect(vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1]).toMatchObject({
            starts_on: '2026-09-01',
        });
    });

    it('offers the stored start date back for cancelling', async () => {
        vi.mocked(adminApi.updateWorkerProfile).mockClear();
        const queryClient = new QueryClient({
            defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
        });
        render(
            <QueryClientProvider client={queryClient}>
                <ToastProvider>
                    <WorkerCardModal
                        worker={{ ...worker, starts_on: '2026-09-01' }}
                        onClose={onClose}
                    />
                </ToastProvider>
            </QueryClientProvider>,
        );
        await contactsLoaded();

        expect(screen.getByLabelText('Дата виходу')).toHaveValue('2026-09-01');
        await userEvent.clear(screen.getByLabelText('Дата виходу'));
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() => expect(adminApi.updateWorkerProfile).toHaveBeenCalled());
        // null, not an omitted key: «вже працює» is an answer.
        expect(vi.mocked(adminApi.updateWorkerProfile).mock.calls[0]?.[1]).toMatchObject({
            starts_on: null,
        });
    });

    it('keeps the save button inert until something changes', async () => {
        renderCard();
        await contactsLoaded();

        expect(screen.getByRole('button', { name: 'Зберегти' })).toBeDisabled();
        await userEvent.type(screen.getByLabelText('Телефон'), '4');
        expect(screen.getByRole('button', { name: 'Зберегти' })).toBeEnabled();
    });

    it('shows whose number it is when the server refuses one', async () => {
        vi.mocked(adminApi.updateWorkerProfile).mockRejectedValue(
            new Error('Цей номер телефону вже використовує: Іван Петренко'),
        );
        renderCard();
        await contactsLoaded();

        await userEvent.type(screen.getByLabelText('Телефон'), '9');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Цей номер телефону вже використовує: Іван Петренко',
        );
        expect(onClose).not.toHaveBeenCalled();
    });
});
