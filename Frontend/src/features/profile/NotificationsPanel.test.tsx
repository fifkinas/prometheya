import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { authApi } from '@/api/authService';
import type {
    NotificationKind,
    NotificationMode,
    NotificationPrefsAnswer,
} from '@/api/notificationPrefs.schema';
import { ToastProvider } from '@/components/ui';
import NotificationsPanel from './NotificationsPanel';

vi.mock('@/api/authService', () => ({
    authApi: { getNotificationPrefs: vi.fn(), updateNotificationPrefs: vi.fn() },
}));

const KINDS: NotificationKind[] = [
    {
        code: 'login_2fa',
        label_uk: 'Підтвердження входу',
        importance: 'important',
        mutable: false,
        mutable_note: '',
        eligible: true,
    },
    // Fixed for THIS reader rather than for everybody: a senior may not decline
    // an announcement from management and a foreman may (owner, 12.09.2026), so
    // the server sends the reason down beside the row.
    {
        code: 'broadcast',
        label_uk: 'Повідомлення від керівництва',
        importance: 'important',
        mutable: false,
        mutable_note: 'вимикає лише бригадир і вище',
        eligible: true,
    },
    {
        code: 'component_down',
        label_uk: 'Частина системи не відповідає',
        importance: 'important',
        mutable: true,
        mutable_note: '',
        eligible: true,
    },
    {
        code: 'shift_submitted',
        label_uk: 'Бригадир здав звіт',
        importance: 'routine',
        mutable: true,
        mutable_note: '',
        eligible: true,
    },
    // Not this person's: a foreman is never offered the backup notice.
    {
        code: 'backup_ok',
        label_uk: 'Бекап бази вдався',
        importance: 'routine',
        mutable: true,
        mutable_note: '',
        eligible: false,
    },
];

const answer = (mode: NotificationMode, muted: string[] = []): NotificationPrefsAnswer => ({
    prefs: { mode, muted_kinds: muted },
    kinds: KINDS,
});

function renderPanel() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>{children}</ToastProvider>
        </QueryClientProvider>
    );
    render(<NotificationsPanel />, { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(authApi.getNotificationPrefs).mockResolvedValue(answer('all'));
    vi.mocked(authApi.updateNotificationPrefs).mockResolvedValue(
        answer('all', ['shift_submitted']),
    );
});

/**
 * «Сповіщення» («К-N17»). What these tests are really about is the two things
 * the screen must not pretend: it offers only what this person's rights make
 * theirs, and it says out loud which messages arrive whatever the switches say.
 */
describe('the notifications tab', () => {
    it('offers only the kinds this account is eligible for', async () => {
        renderPanel();

        expect(await screen.findByRole('switch', { name: /Бригадир здав звіт/ })).toBeVisible();
        // A switch that changes nothing is worse than no switch at all.
        expect(screen.queryByRole('switch', { name: /Бекап бази вдався/ })).not.toBeInTheDocument();
    });

    it('draws the security kind on, fixed, and says why', async () => {
        renderPanel();

        const fixed = await screen.findByRole('switch', { name: /Підтвердження входу/ });
        expect(fixed).toBeChecked();
        expect(fixed).toBeDisabled();
        expect(screen.getByText('завжди надходить')).toBeInTheDocument();
    });

    it('gives a switch fixed by rank the server’s reason, not «завжди надходить»', async () => {
        renderPanel();

        const announcement = await screen.findByRole('switch', {
            name: /Повідомлення від керівництва/,
        });
        expect(announcement).toBeChecked();
        expect(announcement).toBeDisabled();
        // His foreman CAN switch this one off. «Завжди надходить» here would be
        // a claim about everybody's phone made from one person's rights.
        expect(screen.getByText('вимикає лише бригадир і вище')).toBeInTheDocument();
    });

    it('sends the code of the kind that was switched off, and names it', async () => {
        const user = userEvent.setup();
        renderPanel();

        await user.click(await screen.findByRole('switch', { name: /Бригадир здав звіт/ }));

        await waitFor(() =>
            expect(authApi.updateNotificationPrefs).toHaveBeenCalledWith({
                muted_kinds: ['shift_submitted'],
            }),
        );
        expect(await screen.findByText('Сповіщення «Бригадир здав звіт» вимкнено')).toBeVisible();
    });

    it('saves the mode on its own and says which one is now in force', async () => {
        const user = userEvent.setup();
        vi.mocked(authApi.updateNotificationPrefs).mockResolvedValue(answer('important'));
        renderPanel();

        await user.click(await screen.findByRole('radio', { name: 'Лише важливі' }));

        await waitFor(() =>
            expect(authApi.updateNotificationPrefs).toHaveBeenCalledWith({ mode: 'important' }),
        );
        expect(await screen.findByText('Режим сповіщень: лише важливі')).toBeVisible();
        // The routine section says it is no longer arriving, rather than
        // leaving three switches that look live.
        expect(screen.getByText('Зараз не надходять — через режим вище.')).toBeInTheDocument();
    });

    it('stops promising the important kinds arrive once the mode is «Вимкнено»', async () => {
        vi.mocked(authApi.getNotificationPrefs).mockResolvedValue(answer('off'));
        renderPanel();

        // «Вимкнено» is the mode this whole tab exists to make honest. The rows
        // nobody here may switch off still arrive and still say so, each with
        // its own reason; the heading above them must not go on promising the
        // rest, and must not name one reason when there are two.
        expect(
            await screen.findByText('Зараз надходять лише ті, які ви не можете вимкнути.'),
        ).toBeVisible();
        expect(screen.queryByText('Надходять і в режимі «Лише важливі».')).not.toBeInTheDocument();
    });

    it('keeps the switch where the server left it when the save is refused', async () => {
        const user = userEvent.setup();
        const refusal =
            'Сповіщення «Бригадир здав звіт» надходить завжди — його не можна вимкнути.';
        vi.mocked(authApi.updateNotificationPrefs).mockRejectedValue(new Error(refusal));
        renderPanel();

        const toggle = await screen.findByRole('switch', { name: /Бригадир здав звіт/ });
        await user.click(toggle);

        // The server's own sentence, not a house error: it names the kind and
        // what to do next (invariant 29).
        expect(await screen.findByText(refusal)).toBeVisible();
        expect(toggle).toBeChecked();
    });
});
