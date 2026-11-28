import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { BackupStateSchema, directorApi, type BackupState } from '@/api/director.api';
import { ToastProvider } from '@/components/ui';
import BackupPanel from './BackupPanel';

vi.mock('@/api/director.api', async (importOriginal) => {
    const original = await importOriginal<typeof import('@/api/director.api')>();
    return {
        ...original,
        directorApi: {
            getBackupState: vi.fn(),
            runBackupNow: vi.fn(),
            sealBackupCopy: vi.fn(),
            sealedBackupUrl: original.directorApi.sealedBackupUrl,
        },
    };
});

const RULES = {
    schedule: ['04:00', '18:10'],
    keep_days: 30,
    keep_minimum: 7,
    key_set: true,
    drive: { kind: 'oauth_token' as const, email: null, key_id: null },
    vault_copy: null,
};

// The backend's sentence (heartbeat.VAULT_COPY_NOT_CONFIGURED), as the card receives it.
const VAULT_NOT_CONFIGURED =
    'Копії сховища паролів не налаштовано: немає ключа VAULT_BACKUP_PUBLIC_KEY. Крок Ш-15 — ключ на резервному боксі, його відкритий рядок у змінну GitHub, деплой.';

const NO_KEY =
    'BACKUP_ENCRYPTION_KEY не задано. Бекап скасовано: без ключа дамп з ПІБ, телефонами, хешами PIN і ставками поїхав би на Google Drive у відкритому вигляді.';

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
    vi.useRealTimers();
    vi.restoreAllMocks();
});

describe('BackupPanel («И-1»: four states, no spinner)', () => {
    it('nothing remembered: says so, and where the night’s report goes', async () => {
        vi.mocked(directorApi.getBackupState).mockResolvedValue(state({}));
        renderPanel();

        expect(
            await screen.findByText(
                'Остання копія невідома: у Redis немає запису про жодну копію — так буває після перезапуску сервера і до першої копії. Звіт про кожну копію за розкладом (04:00 і 18:10) приходить у Telegram.',
            ),
        ).toBeInTheDocument();
        // The rules in words, from the server's own numbers.
        expect(screen.getByText('За розкладом — щодня о 04:00 і 18:10.')).toBeInTheDocument();
        expect(
            screen.getByText('На Диску зберігається 30 днів, не менше 7 копій.'),
        ).toBeInTheDocument();
        expect(
            screen.getByText(
                'Старіші копії переносяться в кошик Диску — Google видаляє їх звідти через 30 днів.',
            ),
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

describe('the Drive identity («И-7a»): which credential the uploads use', () => {
    it('the service account: its address and the first eight characters of its key', async () => {
        vi.mocked(directorApi.getBackupState).mockResolvedValue(
            state({
                drive: {
                    kind: 'service_account',
                    email: 'prometheya-erp@plant-project.iam.gserviceaccount.com',
                    key_id: '3f9a1c2e',
                },
            }),
        );
        renderPanel();

        expect(
            await screen.findByText(
                'Google Диск: сервісний акаунт prometheya-erp@plant-project.iam.gserviceaccount.com, ключ …3f9a1c2e',
            ),
        ).toBeInTheDocument();
    });

    it('the personal token: named as the legacy way', async () => {
        vi.mocked(directorApi.getBackupState).mockResolvedValue(state({}));
        renderPanel();

        expect(
            await screen.findByText('Google Диск: особистий токен (застарілий спосіб — див. И-7)'),
        ).toBeInTheDocument();
    });

    it('no credential: said with what brings the uploads back', async () => {
        vi.mocked(directorApi.getBackupState).mockResolvedValue(
            state({ drive: { kind: 'none', email: null, key_id: null } }),
        );
        renderPanel();

        expect(
            await screen.findByText(
                'Google Диск: облікових даних немає — копії на Диск не завантажаться, доки ключ не вставлено в секрет GDRIVE_SERVICE_ACCOUNT_JSON і не зроблено деплой.',
            ),
        ).toBeInTheDocument();
    });

    it('an account file that does not parse: no address is invented', async () => {
        vi.mocked(directorApi.getBackupState).mockResolvedValue(
            state({ drive: { kind: 'service_account', email: null, key_id: null } }),
        );
        renderPanel();

        expect(
            await screen.findByText(
                'Google Диск: файл ключа сервісного акаунта не читається — вставте ключ у секрет GDRIVE_SERVICE_ACCOUNT_JSON заново і зробіть деплой.',
            ),
        ).toBeInTheDocument();
        expect(screen.queryByText(/сервісний акаунт null/)).not.toBeInTheDocument();
    });

    it('the schema refuses a kind the server does not send', () => {
        const parsed = BackupStateSchema.safeParse({
            ...state({}),
            drive: { kind: 'oauth', email: null, key_id: null },
        });
        expect(parsed.success).toBe(false);
        expect(BackupStateSchema.safeParse(state({})).success).toBe(true);
    });
});

describe('the vault copy line', () => {
    it('no vault watched: no line at all', async () => {
        vi.mocked(directorApi.getBackupState).mockResolvedValue(state({}));
        renderPanel();

        expect(await screen.findByText(/Google Диск/)).toBeInTheDocument();
        expect(screen.queryByText(/[Сс]ховищ/)).not.toBeInTheDocument();
    });

    it('before the key: the step in the warning tone, not an outage', async () => {
        vi.mocked(directorApi.getBackupState).mockResolvedValue(
            state({ vault_copy: { state: 'not_configured', words: VAULT_NOT_CONFIGURED } }),
        );
        renderPanel();

        const line = await screen.findByText(VAULT_NOT_CONFIGURED);
        expect(line.className).toContain('bg-warning/10');
        expect(line.className).not.toContain('danger');
    });

    it('a missed night: the danger tone with the backend words', async () => {
        vi.mocked(directorApi.getBackupState).mockResolvedValue(
            state({
                vault_copy: {
                    state: 'down',
                    words: 'копія сховища не робилася з 22.10.2026 02:20',
                },
            }),
        );
        renderPanel();

        const line = await screen.findByText(
            'Сховище паролів: копія сховища не робилася з 22.10.2026 02:20',
        );
        expect(line.className).toContain('bg-danger/10');
    });

    it('the schema refuses a state the server does not send', () => {
        const parsed = BackupStateSchema.safeParse(
            state({ vault_copy: { state: 'stale' as 'down', words: 'x' } }),
        );
        expect(parsed.success).toBe(false);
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

    it('«Завантажити копію (.sql.enc)» seals first, then the browser downloads the file by its token', async () => {
        vi.mocked(directorApi.getBackupState).mockResolvedValue(state({}));
        vi.mocked(directorApi.sealBackupCopy).mockResolvedValue({
            token: 'a'.repeat(32),
            file_name: 'prometheya_db_backup_2026-10-19_09-12_manual.sql.enc',
        });
        const clicked: HTMLAnchorElement[] = [];
        vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
            this: HTMLAnchorElement,
        ) {
            clicked.push(this);
        });
        const open = vi.spyOn(window, 'open').mockImplementation(() => null);
        renderPanel();
        const user = userEvent.setup();

        await user.click(
            await screen.findByRole('button', { name: 'Завантажити копію (.sql.enc)' }),
        );

        await waitFor(() => {
            expect(clicked).toHaveLength(1);
        });
        expect(directorApi.sealBackupCopy).toHaveBeenCalledTimes(1);
        expect(clicked[0]!.href).toMatch(/\/api\/v1\/director\/backup\/download\/a{32}$/);
        expect(clicked[0]!.download).toBe('prometheya_db_backup_2026-10-19_09-12_manual.sql.enc');
        // No new tab: a tab is where raw JSON used to land.
        expect(open).not.toHaveBeenCalled();
    });

    it.each([
        [403, 'Резервні копії бази робить і завантажує лише програміст'],
        [429, 'Забагато спроб. Спробуйте пізніше.'],
        [409, 'pg_dump завершився з кодом 1: connection refused'],
    ])(
        'a refused download (%i) is the server’s sentence on the card, and nothing is downloaded',
        async (status, detail) => {
            vi.mocked(directorApi.getBackupState).mockResolvedValue(state({}));
            vi.mocked(directorApi.sealBackupCopy).mockRejectedValue(
                new ApiError(status, { detail }),
            );
            const click = vi.spyOn(HTMLAnchorElement.prototype, 'click');
            const open = vi.spyOn(window, 'open').mockImplementation(() => null);
            renderPanel();
            const user = userEvent.setup();

            await user.click(
                await screen.findByRole('button', { name: 'Завантажити копію (.sql.enc)' }),
            );

            expect(await screen.findByRole('alert')).toHaveTextContent(detail);
            expect(click).not.toHaveBeenCalled();
            expect(open).not.toHaveBeenCalled();
        },
    );
});

describe('without the key', () => {
    it('both buttons are off and the job’s own sentence stands under them', async () => {
        vi.mocked(directorApi.getBackupState).mockResolvedValue(state({ key_set: false }));
        renderPanel();

        expect(await screen.findByText(NO_KEY)).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Зробити копію зараз' })).toBeDisabled();
        expect(screen.getByRole('button', { name: 'Завантажити копію (.sql.enc)' })).toBeDisabled();
        expect(directorApi.runBackupNow).not.toHaveBeenCalled();
        expect(directorApi.sealBackupCopy).not.toHaveBeenCalled();
    });
});

describe('polling', () => {
    it('re-reads every 5 s while a copy is being made, and stops once it ends', async () => {
        vi.useFakeTimers({ shouldAdvanceTime: true });
        vi.mocked(directorApi.getBackupState)
            .mockResolvedValueOnce(
                state({ running: { since: '2026-10-09T23:41:05+03:00', by: 'Програміст' } }),
            )
            .mockResolvedValue(
                state({
                    last: {
                        at: '2026-10-09T23:42:10+03:00',
                        ok: true,
                        size_bytes: 1024 ** 2,
                        verify_note: null,
                        link: null,
                        started_by: 'Програміст',
                        error: null,
                    },
                }),
            );
        renderPanel();

        expect(
            await screen.findByText('Створюється… почав Програміст о 23:41'),
        ).toBeInTheDocument();
        await act(async () => {
            await vi.advanceTimersByTimeAsync(5_000);
        });
        expect(
            await screen.findByText('Остання копія: 09.10.2026 23:42, 1 МБ. Почав Програміст.'),
        ).toBeInTheDocument();
        const reads = vi.mocked(directorApi.getBackupState).mock.calls.length;

        await act(async () => {
            await vi.advanceTimersByTimeAsync(20_000);
        });
        expect(vi.mocked(directorApi.getBackupState).mock.calls.length).toBe(reads);
    });
});

describe('a copy that waits on the server («И-13»)', () => {
    const KEPT = {
        name: 'prometheya_db_backup_2026-11-27_18-10.sql.enc',
        made_at: '2026-11-27T18:10:00+02:00',
        size_bytes: 44_642_808,
        reason: 'Google Диск не відповідає (тайм-аут), спроб: 3',
        next_try_at: '2026-11-27T18:12:00+02:00',
    };

    it('one line per kept copy under the last run: when, how big, why, the next try', async () => {
        vi.mocked(directorApi.getBackupState).mockResolvedValue(
            state({
                last: {
                    at: '2026-11-27T18:10:19+02:00',
                    ok: false,
                    size_bytes: 44_642_808,
                    verify_note: 'Копію перевірено відновленням: 107 таблиць, 29771 рядків.',
                    link: null,
                    started_by: null,
                    error: 'Дамп створено, але завантажити його на Google Диск не вдалося: Google Диск не відповідає (тайм-аут), спроб: 3',
                    kept: true,
                    next_try_at: '2026-11-27T18:12:00+02:00',
                },
                kept: [KEPT],
            }),
        );
        renderPanel();

        expect(
            await screen.findByText(
                'На сервері чекає завантаження: копія від 27.11 18:10 (42,6 МБ). Причина: Google Диск не відповідає (тайм-аут), спроб: 3. Наступна спроба о 18:12.',
            ),
        ).toBeInTheDocument();
    });

    it('an older payload without the list still parses, and draws no such line', async () => {
        expect(BackupStateSchema.safeParse(state({})).success).toBe(true);
        expect(BackupStateSchema.safeParse(state({ kept: [KEPT] })).success).toBe(true);
        vi.mocked(directorApi.getBackupState).mockResolvedValue(state({}));
        renderPanel();

        await screen.findByText(/Остання копія невідома/);
        expect(screen.queryByText(/На сервері чекає завантаження/)).not.toBeInTheDocument();
    });
});
