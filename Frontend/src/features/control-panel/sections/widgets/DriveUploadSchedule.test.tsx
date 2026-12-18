/**
 * «Вивантаження на Google Диск» — the weekday switches and the button reading
 * «Пропустити сьогодні» (batch «Д9», owner 29.08.2026).
 *
 * The two things worth pinning are both about honesty. A switch must follow
 * the server's answer rather than the click, because a refused write that
 * leaves the control looking saved is a plant that thinks it turned Sunday off
 * and finds a file there on Monday. And «пропустити» must say out loud that it
 * skips only the upload — the day is still closed and the workbooks are still
 * made, which is the opposite of what the word suggests on its own.
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import DriveUploadSchedule from './DriveUploadSchedule';
import { directorApi, type ExportUploadSettings } from '@/api/director.api';
import { ToastProvider } from '@/components/ui';

vi.mock('@/api/director.api', () => ({
    directorApi: { getExportSettings: vi.fn(), saveExportSettings: vi.fn() },
}));

const TODAY = '2026-09-02';

const settings = (over: Partial<ExportUploadSettings> = {}): ExportUploadSettings => ({
    days: {
        upload_mon: true,
        upload_tue: true,
        upload_wed: true,
        upload_thu: true,
        upload_fri: true,
        upload_sat: true,
        upload_sun: true,
    },
    skip_upload_date: null,
    skip_upload_until: null,
    today: TODAY,
    ...over,
});

function renderSchedule() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>{children}</ToastProvider>
        </QueryClientProvider>
    );
    return render(<DriveUploadSchedule />, { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(directorApi.getExportSettings).mockResolvedValue(settings());
    vi.mocked(directorApi.saveExportSettings).mockResolvedValue(settings());
});

describe('DriveUploadSchedule', () => {
    it('draws all seven days and sends only the one that was moved', async () => {
        const user = userEvent.setup();
        const off = settings({ days: { ...settings().days, upload_sun: false } });
        vi.mocked(directorApi.saveExportSettings).mockResolvedValue(off);
        renderSchedule();

        expect(await screen.findAllByRole('switch')).toHaveLength(7);
        await user.click(screen.getByRole('switch', { name: 'Нд' }));

        // One key, not the week: a browser open all afternoon must not carry an
        // opinion about the six days somebody else may have changed.
        await waitFor(() =>
            expect(directorApi.saveExportSettings).toHaveBeenCalledWith({
                days: { upload_sun: false },
            }),
        );
        await waitFor(() => expect(screen.getByRole('switch', { name: 'Нд' })).not.toBeChecked());
    });

    it('leaves the switch where it was when the server refuses', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.saveExportSettings).mockRejectedValue(
            new Error('Немає права змінювати розклад'),
        );
        renderSchedule();

        await user.click(await screen.findByRole('switch', { name: 'Сб' }));

        expect(await screen.findByRole('alert')).toHaveTextContent('Немає права змінювати розклад');
        expect(screen.getByRole('switch', { name: 'Сб' })).toBeChecked();
    });

    it('offers the skip, and says so once today is skipped', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.saveExportSettings).mockResolvedValue(
            settings({ skip_upload_date: TODAY }),
        );
        renderSchedule();

        await user.click(await screen.findByRole('button', { name: 'Пропустити сьогодні' }));

        await waitFor(() =>
            expect(directorApi.saveExportSettings).toHaveBeenCalledWith({ skip_today: true }),
        );
        expect(await screen.findByText('Сьогодні пропущено')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Скасувати пропуск' })).toBeInTheDocument();
    });

    it('reads a skip left over from yesterday as no skip at all', async () => {
        // The column holds a date, and the panel compares it against the
        // server's «today» rather than the browser's clock: the plant runs on
        // Kyiv time and the laptop in the office may not.
        vi.mocked(directorApi.getExportSettings).mockResolvedValue(
            settings({ skip_upload_date: '2026-09-01' }),
        );
        renderSchedule();

        expect(
            await screen.findByRole('button', { name: 'Пропустити сьогодні' }),
        ).toBeInTheDocument();
        expect(screen.queryByText('Сьогодні пропущено')).not.toBeInTheDocument();
    });

    it('states that a skipped day is still closed and still printed', async () => {
        // Without this sentence «Пропустити сьогодні» reads as «do not do the
        // paperwork», which is the one thing it must never mean.
        renderSchedule();

        const note = await screen.findByText(/лише відправку файлів на Диск/);
        expect(note).toHaveTextContent('звіти сформовано');
        expect(note).not.toHaveTextContent('паперов');
        expect(note).toHaveTextContent('вивантажує попри розклад');
    });
});

/**
 * The pause of up to a fortnight («К-N1», owner 11.09.2026).
 *
 * What is pinned here is what the card SAYS while it runs. A pause is set once
 * and then read for days by somebody wondering where a report went, so the
 * status has to name the day the files come back — and the sentence about the
 * backups has to be on screen, because «вивантаження зупинено» read beside a
 * nightly backup job is exactly the sentence that would stop somebody checking
 * whether their data is safe.
 */
describe('DriveUploadSchedule pause', () => {
    it('pauses for the number of days that was typed', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.saveExportSettings).mockResolvedValue(
            settings({ skip_upload_date: TODAY, skip_upload_until: '2026-09-04' }),
        );
        renderSchedule();

        await user.type(await screen.findByLabelText('Пауза на N днів'), '3');
        await user.click(screen.getByRole('button', { name: 'Призупинити на 3 дні' }));

        await waitFor(() =>
            expect(directorApi.saveExportSettings).toHaveBeenCalledWith({ skip_days: 3 }),
        );
        expect(await screen.findByText('Звіти не йдуть на Drive до 04.09')).toBeInTheDocument();
    });

    it('refuses a pause longer than a fortnight before sending it', async () => {
        const user = userEvent.setup();
        renderSchedule();

        await user.type(await screen.findByLabelText('Пауза на N днів'), '15');

        expect(screen.getByText('Пауза - від 1 до 14 днів')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Призупинити' })).toBeDisabled();
        expect(directorApi.saveExportSettings).not.toHaveBeenCalled();
    });

    it('cancels a running pause in one press', async () => {
        const user = userEvent.setup();
        vi.mocked(directorApi.getExportSettings).mockResolvedValue(
            settings({ skip_upload_date: TODAY, skip_upload_until: '2026-09-05' }),
        );
        renderSchedule();

        expect(await screen.findByText('Звіти не йдуть на Drive до 05.09')).toBeInTheDocument();
        // The one-day button is out of the way while a pause runs, because
        // «Скасувати пропуск» beside a pause of five days says the wrong thing
        // about both of them.
        expect(
            screen.queryByRole('button', { name: 'Пропустити сьогодні' }),
        ).not.toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: 'Скасувати паузу' }));

        await waitFor(() =>
            expect(directorApi.saveExportSettings).toHaveBeenCalledWith({ skip_today: false }),
        );
        expect(
            await screen.findByRole('button', { name: 'Пропустити сьогодні' }),
        ).toBeInTheDocument();
    });

    it('still names the pause on its last day', async () => {
        // The closed range read from the end nobody tests: the server refuses
        // the upload on the last day too, and answers the evening notice with
        // «пауза до 02.09». A card that had already gone back to the one-day
        // button would be denying a pause that is still running — on the very
        // day somebody is looking for the report it is holding.
        vi.mocked(directorApi.getExportSettings).mockResolvedValue(
            settings({ skip_upload_date: '2026-08-31', skip_upload_until: TODAY }),
        );
        renderSchedule();

        expect(await screen.findByText('Звіти не йдуть на Drive до 02.09')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Скасувати паузу' })).toBeInTheDocument();
        // And the one-day button stays out of reach, so the press that would
        // shrink the running pause to today is not on the card at all.
        expect(
            screen.queryByRole('button', { name: 'Пропустити сьогодні' }),
        ).not.toBeInTheDocument();
    });

    it('reads a pause that ended yesterday as no pause at all', async () => {
        vi.mocked(directorApi.getExportSettings).mockResolvedValue(
            settings({ skip_upload_date: '2026-08-28', skip_upload_until: '2026-09-01' }),
        );
        renderSchedule();

        expect(
            await screen.findByRole('button', { name: 'Пропустити сьогодні' }),
        ).toBeInTheDocument();
        expect(screen.queryByText(/Звіти не йдуть на Drive/)).not.toBeInTheDocument();
    });

    it('says that no pause ever stops the nightly backups', async () => {
        renderSchedule();

        expect(
            await screen.findByText(
                'Нічні резервні копії це не зупиняє - вони вивантажуються завжди.',
            ),
        ).toBeInTheDocument();
    });
});
