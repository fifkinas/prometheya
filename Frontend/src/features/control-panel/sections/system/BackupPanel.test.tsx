import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { directorApi, type BackupState } from '@/api/director.api';
import { ToastProvider } from '@/components/ui';
import BackupPanel from './BackupPanel';

vi.mock('@/api/director.api', async (importOriginal) => {
    const original = await importOriginal<typeof import('@/api/director.api')>();
    return {
        ...original,
        directorApi: {
            getBackupState: vi.fn(),
            runBackupNow: vi.fn(),
            backupDownloadUrl: original.directorApi.backupDownloadUrl,
        },
    };
});

const RULES = {
    schedule: ['04:00', '18:10'],
    keep_days: 30,
    keep_minimum: 7,
};

const state = (over: Partial<BackupState>): BackupState => ({
    running: null,
    last: null,
    ...RULES,
    ...over,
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
    return render(<BackupPanel />, { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(directorApi.runBackupNow).mockResolvedValue(undefined);
});

afterEach(() => {
    vi.restoreAllMocks();
});

describe('BackupPanel («И-1»: four states, no spinner)', () => {
    it('nothing remembered: says so, and where the night’s report goes', async () => {
        vi.mocked(directorApi.getBackupState).mockResolvedValue(state({}));
        renderPanel();

        expect(
            await screen.findByText(
                'Остання копія невідома: сервер перезапускався. Звіт про кожну копію за розкладом (04:00 і 18:10) приходить у Telegram.',
            ),
        ).toBeInTheDocument();
        // The rules in words, from the server's own numbers.
        expect(screen.getByText('За розкладом — щодня о 04:00 і 18:10.')).toBeInTheDocument();
        expect(
            screen.getByText('На Диску зберігається 30 днів, не менше 7 копій.'),
        ).toBeInTheDocument();
    });

    it('the last copy good: when, how big, the restore proof, who pressed it, the Drive link', async () => {
        vi.mocked(directorApi.getBackupState).mockResolvedValue(
            state({
                last: {
                    at: '2026-10-09T04:00:12+03:00',
                    ok: true,
                    size_bytes: 40_055_603,
                    verify_note: 'Копію перевірено відновленням: 66 таблиць, 409 рядків.',
                    link: 'https://drive.example/file',
                    started_by: 'Погорєлов Станіслав',
                    error: null,
                },
            }),
        );
        renderPanel();

        expect(
            await screen.findByText(
                'Остання копія: 09.10.2026 04:00, 38,2 МБ. Почав Погорєлов Станіслав.',
            ),
        ).toBeInTheDocument();
        expect(
            screen.getByText('Копію перевірено відновленням: 66 таблиць, 409 рядків.'),
        ).toBeInTheDocument();
        expect(screen.getByRole('link', { name: 'Відкрити на Диску' })).toHaveAttribute(
            'href',
            'https://drive.example/file',
        );
    });

    it('the last copy failed: the job’s own words, and no Drive link', async () => {
        vi.mocked(directorApi.getBackupState).mockResolvedValue(
            state({
                last: {
                    at: '2026-10-10T18:10:03+03:00',
                    ok: false,
                    size_bytes: null,
                    verify_note: null,
                    link: null,
                    started_by: null,
                    error: 'pg_dump завершився з кодом 1: connection refused',
                },
            }),
        );
        renderPanel();

        expect(
            await screen.findByText('Остання копія 10.10.2026 18:10 не вдалася.'),
        ).toBeInTheDocument();
        expect(
            screen.getByText('pg_dump завершився з кодом 1: connection refused'),
        ).toBeInTheDocument();
        expect(screen.queryByRole('link', { name: 'Відкрити на Диску' })).not.toBeInTheDocument();
    });

    it('a copy being made: who and since when, and the button says why it is off', async () => {
        vi.mocked(directorApi.getBackupState).mockResolvedValue(
            state({ running: { since: '2026-10-09T23:41:05+03:00', by: 'Програміст' } }),
        );
        renderPanel();

        expect(
            await screen.findByText('Створюється… почав Програміст о 23:41'),
        ).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Зробити копію зараз' })).toBeDisabled();
        expect(
            screen.getByText('Недоступно, поки створюється попередня копія'),
        ).toBeInTheDocument();
        // The download is a separate dump and does not wait for the lock.
        expect(screen.getByRole('button', { name: 'Завантажити копію (.sql.enc)' })).toBeEnabled();
    });

    it('a scheduled copy being made is named as the schedule', async () => {
        vi.mocked(directorApi.getBackupState).mockResolvedValue(
            state({ running: { since: '2026-10-10T04:00:01+03:00', by: null } }),
        );
        renderPanel();

        expect(
            await screen.findByText('Створюється… за розкладом, почалося о 04:00'),
        ).toBeInTheDocument();
    });
});

describe('the two buttons', () => {
    it('«Зробити копію зараз» starts the run and the card re-reads the state', async () => {
        vi.mocked(directorApi.getBackupState)
            .mockResolvedValueOnce(state({}))
            .mockResolvedValue(
                state({ running: { since: '2026-10-09T23:41:05+03:00', by: 'Програміст' } }),
            );
        renderPanel();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: 'Зробити копію зараз' }));

        await waitFor(() => {
            expect(directorApi.runBackupNow).toHaveBeenCalledTimes(1);
        });
        expect(
            await screen.findByText('Створюється… почав Програміст о 23:41'),
        ).toBeInTheDocument();
    });

    it('a refused run is said in the server’s own sentence, and nothing pretends it ran', async () => {
        vi.mocked(directorApi.getBackupState).mockResolvedValue(state({}));
        vi.mocked(directorApi.runBackupNow).mockRejectedValue(
            new ApiError(409, {
                detail: 'Копія вже створюється — почав Програміст о 23:41',
            }),
        );
        renderPanel();
        const user = userEvent.setup();

        await user.click(await screen.findByRole('button', { name: 'Зробити копію зараз' }));

        expect(
            await screen.findByText('Копія вже створюється — почав Програміст о 23:41'),
        ).toBeInTheDocument();
        expect(screen.queryByText(/Копію запущено/)).not.toBeInTheDocument();
    });

    it('«Завантажити копію (.sql.enc)» opens the route in a new tab — the browser downloads it', async () => {
        vi.mocked(directorApi.getBackupState).mockResolvedValue(state({}));
        const open = vi.spyOn(window, 'open').mockImplementation(() => null);
        renderPanel();
        const user = userEvent.setup();

        await user.click(
            await screen.findByRole('button', { name: 'Завантажити копію (.sql.enc)' }),
        );

        expect(open).toHaveBeenCalledWith(
            expect.stringMatching(/\/api\/v1\/director\/backup\/download$/),
            '_blank',
            'noopener',
        );
    });
});
