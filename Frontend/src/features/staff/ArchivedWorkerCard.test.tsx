import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import ArchivedWorkerCard from './ArchivedWorkerCard';
import { adminApi } from '@/api/admin.api';
import { foremanApi } from '@/api/foreman.api';
import { staffApi } from '@/api/staff.api';

vi.mock('@/api/admin.api', () => ({
    adminApi: { getArchivedCard: vi.fn() },
}));
vi.mock('@/api/foreman.api', () => ({
    foremanApi: { checkSession: vi.fn() },
}));
vi.mock('@/api/staff.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/staff.api')>();
    return { ...actual, staffApi: { getSpecializations: vi.fn() } };
});

const CARD = {
    id: 12,
    unique_code: '101',
    full_name: 'Пішов Петро',
    specialization: 'solderer',
    system_role: 'worker',
    archived_at: '2026-08-20T10:15:00+03:00',
    archived_by: 'Директор Дмитро',
    archive_reason: null as string | null,
    phone: '+380671112233',
    email: 'petro@example.com',
    photo_version: 3,
    employment_kind: 'official',
    employed_since: '2021-04-01',
};

function showCard() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );
    return render(
        <ArchivedWorkerCard workerId={12} name="Пішов Петро" onClose={() => undefined} />,
        { wrapper },
    );
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(adminApi.getArchivedCard).mockResolvedValue(CARD);
    vi.mocked(foremanApi.checkSession).mockResolvedValue({
        status: 'success',
        permissions: ['register_workers'],
    });
    vi.mocked(staffApi.getSpecializations).mockResolvedValue({ posts: [] });
});

/**
 * One card, two endings.
 *
 * It is opened from two panels now («К-N16b»): «Архів» and the new
 * «Не пройшли стажування». The footer is the one line that says how this
 * person left, and for a failed trainee it may not say «в архіві» — the owner,
 * 12.09.2026, asked that the word not be written about them anywhere. The badge
 * above it stays, because it names the ending rather than a list.
 */
describe('ArchivedWorkerCard', () => {
    it('says when a leaver went to the archive and who filed it', async () => {
        showCard();

        const card = await screen.findByRole('dialog');

        // The shell is on screen from the first frame and its body arrives with
        // the card request, so the wait belongs on the words, not on the modal.
        await waitFor(() => expect(card).toHaveTextContent(/В архіві з 20\.08\.2026/));
        expect(card).toHaveTextContent(/Директор Дмитро/);
        expect(card).toHaveTextContent(/Табельний номер 101 закріплений за цією людиною назавжди/);
    });

    it('badges a leaver with the word the list behind it no longer prints', async () => {
        showCard();

        expect(await screen.findByText('Звільнений')).toBeInTheDocument();
        expect(screen.queryByText('Дубль реєстрації')).not.toBeInTheDocument();
    });

    it('says a failed trial ended, and never that the person is in an archive', async () => {
        vi.mocked(adminApi.getArchivedCard).mockResolvedValue({
            ...CARD,
            archive_reason: 'internship_failed',
        });
        showCard();

        const card = await screen.findByRole('dialog');

        // Waited for before the refusal below: an empty shell would satisfy an
        // «В архіві» that is merely absent, and prove nothing at all.
        await waitFor(() => expect(card).toHaveTextContent(/Стажування не пройдено 20\.08\.2026/));
        expect(card).not.toHaveTextContent(/В архіві/);
        // The number is why this card exists at all, and it is said either way.
        expect(card).toHaveTextContent(/Табельний номер 101 закріплений за цією людиною назавжди/);
    });

    it('badges a failed trainee with the ending rather than the list', async () => {
        vi.mocked(adminApi.getArchivedCard).mockResolvedValue({
            ...CARD,
            archive_reason: 'internship_failed',
        });
        showCard();

        expect(await screen.findByText('Не пройшов стажування')).toBeInTheDocument();
        expect(screen.queryByText('Звільнений')).not.toBeInTheDocument();
    });
});
