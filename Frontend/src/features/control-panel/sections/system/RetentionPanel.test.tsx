import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import {
    directorApi,
    RetentionWindowsSchema,
    type RetentionKind,
    type RetentionWindows,
} from '@/api/director.api';
import { validateStrict } from '@/api/validate';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import RetentionPanel from './RetentionPanel';

vi.mock('@/api/director.api', async (importOriginal) => {
    const real = await importOriginal<typeof import('@/api/director.api')>();
    return {
        ...real,
        directorApi: {
            getRetentionWindows: vi.fn(),
            previewRetentionWindow: vi.fn(),
            saveRetentionWindows: vi.fn(),
        },
    };
});

const RECORDS: [string, string, string] = ['запис', 'записи', 'записів'];

const kind = (overrides: Partial<RetentionKind> & { code: string }): RetentionKind => ({
    label: overrides.code,
    explain: '',
    group: 'business',
    floor: 30,
    ceiling: 3650,
    default_days: null,
    days: null,
    changed_at: null,
    changed_by: null,
    unit: RECORDS,
    unit_acc: RECORDS,
    tonight: null,
    ...overrides,
});

/** The plant the morning after the deploy: four business kinds forever, two at 30. */
const SEEDED: RetentionWindows = {
    night_at: '03:10',
    kinds: [
        kind({
            code: 'exported_shifts',
            label: 'Експортовані зміни з явкою і виробітком',
            explain:
                'Зміна, здана у звіт, разом з її відмітками явки, правками відміток і виробітком.',
            unit: ['зміна', 'зміни', 'змін'],
            unit_acc: ['зміну', 'зміни', 'змін'],
        }),
        kind({ code: 'attendance_history', label: 'Історія правок явки' }),
        kind({ code: 'worker_journal', label: 'Журнал працівника' }),
        kind({ code: 'cosmetic_journal', label: 'Косметичні записи журналу дій', floor: 7 }),
        kind({
            code: 'sessions',
            label: 'Історія сеансів',
            group: 'technical',
            floor: 7,
            ceiling: 365,
            default_days: 30,
            days: 30,
            changed_at: '2026-10-19T03:30:00+00:00',
            tonight: { rows: 4, oldest: '2026-08-01', until: '2026-09-19' },
        }),
        kind({
            code: 'absent_devices',
            label: 'Зниклі пристрої столів',
            group: 'technical',
            floor: 7,
            ceiling: 365,
            default_days: 30,
            days: 30,
            tonight: { rows: 0, oldest: null, until: '2026-09-19' },
        }),
    ],
};

function renderPanel() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>
                    <RetentionPanel />
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>,
    );
}

const row = async (label: string) => within(await screen.findByRole('group', { name: label }));

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(directorApi.getRetentionWindows).mockResolvedValue(SEEDED);
});

describe('RetentionPanel («Ш-5»: a window per kind, «Назавжди» a value)', () => {
    it('draws the two groups from the payload, each with its sentence', async () => {
        renderPanel();

        expect(await screen.findByRole('heading', { name: 'Ділові записи' })).toBeInTheDocument();
        expect(screen.getByRole('heading', { name: 'Технічні записи' })).toBeInTheDocument();
        expect(
            screen.getByText(/зберігаються назавжди за правилом власника 16\.10\.2026/),
        ).toBeInTheDocument();
        expect(screen.getByText(/«Назавжди» можна вибрати й тут/)).toBeInTheDocument();
        expect(screen.getAllByRole('group')).toHaveLength(6);
        expect(screen.queryByRole('heading', { name: 'Інше' })).not.toBeInTheDocument();
        // Nothing has moved, so the only thing the button could do is fail.
        expect(screen.getByRole('button', { name: 'Зберегти вікна' })).toBeDisabled();
    });

    it('offers only the presets inside the kind’s bounds, then «Інший строк»', async () => {
        renderPanel();

        const sessions = await row('Історія сеансів');
        const offered = within(sessions.getByLabelText('Зберігати'))
            .getAllByRole('option')
            .map((option) => option.textContent);
        // 7–365: «3 роки» does not fit.
        expect(offered).toEqual([
            'Назавжди',
            '30 днів',
            '60 днів',
            '90 днів',
            '180 днів',
            '1 рік',
            'Інший строк…',
        ]);
        const journal = await row('Журнал працівника');
        expect(
            within(journal.getByLabelText('Зберігати')).getByRole('option', { name: '3 роки' }),
        ).toBeInTheDocument();
    });

    it('states who chose what, and what tonight removes', async () => {
        renderPanel();

        const shifts = await row('Експортовані зміни з явкою і виробітком');
        expect(shifts.getByText('Зараз: назавжди — ніхто не змінював')).toBeInTheDocument();
        expect(shifts.queryByText(/Цієї ночі/)).not.toBeInTheDocument();

        const sessions = await row('Історія сеансів');
        expect(
            sessions.getByText('Зараз: 30 днів — з міграції 19.10.2026 06:30'),
        ).toBeInTheDocument();
        expect(
            sessions.getByText('Цієї ночі о 03:10 буде видалено: 4 записи до 19.09.2026'),
        ).toBeInTheDocument();

        const devices = await row('Зниклі пристрої столів');
        expect(
            devices.getByText('Цієї ночі нічого: старших за вікно записів немає'),
        ).toBeInTheDocument();
    });

    it('names the person who set a window', async () => {
        vi.mocked(directorApi.getRetentionWindows).mockResolvedValue({
            ...SEEDED,
            kinds: SEEDED.kinds.map((k) =>
                k.code === 'worker_journal'
                    ? {
                          ...k,
                          days: 60,
                          changed_by: 'Петренко Іван',
                          changed_at: '2026-10-19T06:12:00+00:00',
                          tonight: { rows: 0, oldest: null, until: '2026-08-20' },
                      }
                    : k,
            ),
        });
        renderPanel();

        const journal = await row('Журнал працівника');
        expect(
            journal.getByText('Зараз: 60 днів — встановив Петренко Іван 19.10.2026 09:12'),
        ).toBeInTheDocument();
    });

    it('«Інший строк» opens a number field that refuses outside the bounds', async () => {
        const user = userEvent.setup();
        renderPanel();

        const sessions = await row('Історія сеансів');
        await user.selectOptions(sessions.getByLabelText('Зберігати'), 'other');
        const field = sessions.getByLabelText('Строк, днів');
        expect(sessions.getByText('від 7 до 365')).toBeInTheDocument();
        await user.clear(field);
        await user.type(field, '400');

        expect(
            sessions.getByText('„Історія сеансів“ — від 7 до 365 днів або назавжди'),
        ).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Зберегти вікна' })).toBeDisabled();
    });

    it('a shortening draft shows the preview; a widening one does not', async () => {
        vi.mocked(directorApi.previewRetentionWindow).mockResolvedValue({
            rows: 12,
            oldest: '2026-07-28',
            until: '2026-08-17',
        });
        const user = userEvent.setup();
        renderPanel();

        const shifts = await row('Експортовані зміни з явкою і виробітком');
        await user.selectOptions(shifts.getByLabelText('Зберігати'), '60');

        expect(
            await shifts.findByText(
                'Під це вікно зараз потрапляє 12 змін з 28.07.2026 по 17.08.2026',
            ),
        ).toBeInTheDocument();
        expect(directorApi.previewRetentionWindow).toHaveBeenCalledWith('exported_shifts', 60);

        const sessions = await row('Історія сеансів');
        await user.selectOptions(sessions.getByLabelText('Зберігати'), '90');
        await new Promise((resolve) => setTimeout(resolve, 500));
        expect(directorApi.previewRetentionWindow).not.toHaveBeenCalledWith('sessions', 90);
    });

    it('asks before a shortening save, and sends only the kinds that moved', async () => {
        vi.mocked(directorApi.previewRetentionWindow).mockResolvedValue({
            rows: 12,
            oldest: '2026-07-28',
            until: '2026-08-17',
        });
        vi.mocked(directorApi.saveRetentionWindows).mockResolvedValue({ ...SEEDED, changed: true });
        const user = userEvent.setup();
        renderPanel();

        const shifts = await row('Експортовані зміни з явкою і виробітком');
        await user.selectOptions(shifts.getByLabelText('Зберігати'), '60');
        await user.click(screen.getByRole('button', { name: 'Зберегти вікна' }));

        expect(
            await screen.findByText(
                'Видалити назавжди 12 змін «Експортовані зміни з явкою і виробітком» до 17.08.2026 — цієї ночі о 03:10?',
            ),
        ).toBeInTheDocument();
        expect(
            screen.getByText('Повернути їх зможе лише відновлення з копії.'),
        ).toBeInTheDocument();
        expect(directorApi.saveRetentionWindows).not.toHaveBeenCalled();

        await user.click(screen.getByRole('button', { name: 'Встановити вікно і видаляти' }));

        expect(directorApi.saveRetentionWindows).toHaveBeenCalledWith([
            { kind: 'exported_shifts', days: 60 },
        ]);
        expect(await screen.findByText('Вікна зберігання збережено')).toBeInTheDocument();
    });

    it('a cancelled confirm saves nothing', async () => {
        vi.mocked(directorApi.previewRetentionWindow).mockResolvedValue({
            rows: 3,
            oldest: '2026-08-01',
            until: '2026-08-17',
        });
        const user = userEvent.setup();
        renderPanel();

        const journal = await row('Журнал працівника');
        await user.selectOptions(journal.getByLabelText('Зберігати'), '60');
        await user.click(screen.getByRole('button', { name: 'Зберегти вікна' }));
        await user.click(await screen.findByRole('button', { name: 'Скасувати' }));

        expect(directorApi.saveRetentionWindows).not.toHaveBeenCalled();
    });

    it('widening or «Назавжди» saves without a question', async () => {
        vi.mocked(directorApi.saveRetentionWindows).mockResolvedValue({ ...SEEDED, changed: true });
        const user = userEvent.setup();
        renderPanel();

        const sessions = await row('Історія сеансів');
        await user.selectOptions(sessions.getByLabelText('Зберігати'), 'forever');
        const devices = await row('Зниклі пристрої столів');
        await user.selectOptions(devices.getByLabelText('Зберігати'), '90');
        await user.click(screen.getByRole('button', { name: 'Зберегти вікна' }));

        expect(
            screen.queryByRole('button', { name: 'Встановити вікно і видаляти' }),
        ).not.toBeInTheDocument();
        expect(directorApi.previewRetentionWindow).not.toHaveBeenCalled();
        expect(directorApi.saveRetentionWindows).toHaveBeenCalledWith([
            { kind: 'sessions', days: null },
            { kind: 'absent_devices', days: 90 },
        ]);
    });

    it('a kind of a group the card does not know lands under «Інше»', async () => {
        vi.mocked(directorApi.getRetentionWindows).mockResolvedValue({
            ...SEEDED,
            kinds: [...SEEDED.kinds, kind({ code: 'scans', label: 'Скани', group: 'future' })],
        });
        renderPanel();

        expect(await screen.findByRole('heading', { name: 'Інше' })).toBeInTheDocument();
        expect(screen.getByRole('group', { name: 'Скани' })).toBeInTheDocument();
    });

    it('an answer of another version is a sentence, not a crash', async () => {
        // The one-field payload the card of the morning read before the deploy.
        vi.mocked(directorApi.getRetentionWindows).mockImplementation(
            () =>
                new Promise((resolve) => {
                    resolve(
                        validateStrict(
                            RetentionWindowsSchema,
                            { session_history_days: 30, bounds: {} },
                            'director/retention-windows',
                        ),
                    );
                }),
        );
        renderPanel();

        expect(
            await screen.findByText(
                'Картка отримала відповідь іншої версії сайту — перезавантажте сторінку',
            ),
        ).toBeInTheDocument();
        expect(
            screen.getByRole('button', { name: 'Перезавантажити сторінку' }),
        ).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Зберегти вікна' })).not.toBeInTheDocument();
    });
});
