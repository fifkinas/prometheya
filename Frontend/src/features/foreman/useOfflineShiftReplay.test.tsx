/**
 * The foreman's offline reports, replayed from the book and shown there
 * («СК-43»).
 *
 * The replay used to live on the wall kiosk page, which nobody opens, so a
 * report a close kept with no network was never sent from any device a
 * foreman uses — and nothing on screen said so. The cases that pinned the old
 * replay in `useTabletCore.test.ts` moved here unchanged in meaning: delivery
 * on mount, a refusal kept, overlapping triggers, a refusal not blocking the
 * reports behind it.
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import * as idb from 'idb-keyval';
import * as Sentry from '@sentry/react';

import { ApiError, NetworkError } from '@/api/client';
import { foremanApi } from '@/api/foreman.api';
import { foremanKeys } from '@/api/queryKeys';
import { viewAsApi } from '@/api/viewAs.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import type { SyncShiftPayload } from '@/types';

import OfflineShiftNotice from './OfflineShiftNotice';
import { enqueue } from './offlineShiftQueue';
import { REPLAY_EVERY_MS, useOfflineShiftReplay } from './useOfflineShiftReplay';

vi.mock('idb-keyval', async () => (await import('@/test/idbKeyvalMock')).memoryIdb());
vi.mock('@sentry/react', () => ({ captureException: vi.fn(), captureMessage: vi.fn() }));

const idbStore = (idb as unknown as { _store: Map<string, unknown> })._store;

const report = (date: string, foremanCode = 'F-1'): SyncShiftPayload => ({
    shift_date: date,
    foreman_code: foremanCode,
    attendances: [],
    work_logs: [],
});

const queued = () => idbStore.get('pending_shifts');

/** The book as far as this row goes: the replay and the notice it feeds. */
function Book({
    foremanCode = 'F-1',
    enabled = true,
}: {
    foremanCode?: string;
    enabled?: boolean;
}) {
    const replay = useOfflineShiftReplay({ foremanCode, enabled });
    return (
        <OfflineShiftNotice rows={replay.rows} onRetry={replay.retry} onRemove={replay.remove} />
    );
}

function renderBook(props: { foremanCode?: string; enabled?: boolean } = {}) {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    return { ...render(<Book {...props} />, { wrapper }), queryClient, invalidate };
}

/** Lets every pending promise and the renders they cause settle. */
const settle = () => act(async () => {});

/**
 * Fires the replay's 30 s timer by hand. Fake timers would also stop the
 * polling `waitFor` relies on, so the handler the hook registered is called
 * directly instead.
 */
function watchTimer() {
    const setIntervalSpy = vi.spyOn(window, 'setInterval');
    return async () => {
        const call = setIntervalSpy.mock.calls.findLast(([, ms]) => ms === REPLAY_EVERY_MS);
        if (!call) throw new Error('the replay registered no timer');
        await act(async () => {
            call[0]();
            await Promise.resolve();
        });
    };
}

let viewingAs: Awaited<ReturnType<typeof viewAsApi.current>> = null;

beforeEach(() => {
    idbStore.clear();
    viewingAs = null;
    vi.mocked(Sentry.captureException).mockClear();
    vi.spyOn(viewAsApi, 'current').mockImplementation(() => Promise.resolve(viewingAs));
});

describe('the replay sends only what is the foreman’s own', () => {
    it('delivers queued reports on mount and empties the queue', async () => {
        // Moved from useTabletCore.test.ts.
        idbStore.set('pending_shifts', [report('2026-08-10')]);
        const sync = vi.spyOn(foremanApi, 'syncShift').mockResolvedValue({ status: 'success' });

        renderBook();

        await waitFor(() => {
            expect(sync).toHaveBeenCalledTimes(1);
            expect(queued()).toEqual([]);
        });
    });

    it('leaves another foreman’s report in place and unsent', async () => {
        // The server reads the foreman from the cookie: sent under this
        // session, F-2's crew would land in F-1's shift.
        idbStore.set('pending_shifts', [report('2026-08-10', 'F-2')]);
        const sync = vi.spyOn(foremanApi, 'syncShift').mockResolvedValue({ status: 'success' });

        renderBook();

        expect(
            await screen.findByText(
                'На цьому пристрої є ненадісланий звіт іншого бригадира за 10.08. Він надішлеться, коли той бригадир відкриє тут свою панель.',
            ),
        ).toBeInTheDocument();
        await settle();
        expect(sync).not.toHaveBeenCalled();
        expect(queued()).toEqual([report('2026-08-10', 'F-2')]);
        expect(screen.queryByRole('button')).toBeNull();
    });

    it('sends a report that names nobody to nobody', async () => {
        idbStore.set('pending_shifts', [report('2026-08-10', '')]);
        const sync = vi.spyOn(foremanApi, 'syncShift').mockResolvedValue({ status: 'success' });

        renderBook();
        await settle();
        await settle();

        expect(sync).not.toHaveBeenCalled();
        expect(queued()).toHaveLength(1);
    });

    it('sends nothing while the book may not submit', async () => {
        idbStore.set('pending_shifts', [report('2026-08-10')]);
        const sync = vi.spyOn(foremanApi, 'syncShift').mockResolvedValue({ status: 'success' });

        renderBook({ enabled: false });
        await screen.findByText(/Звіт за 10\.08 збережено на цьому пристрої/);
        await settle();

        expect(sync).not.toHaveBeenCalled();
        expect(queued()).toHaveLength(1);
    });

    it('sends nothing in the view-as mode, where the server refuses every write', async () => {
        viewingAs = { name: 'Петренко Іван', code: 'F-1', expires_at: '2026-11-11T15:00:00+02:00' };
        idbStore.set('pending_shifts', [report('2026-08-10')]);
        const sync = vi.spyOn(foremanApi, 'syncShift').mockResolvedValue({ status: 'success' });

        renderBook();
        await screen.findByText(/Звіт за 10\.08 збережено на цьому пристрої/);
        await settle();

        expect(sync).not.toHaveBeenCalled();
    });
});

describe('a report the server did not answer waits', () => {
    it.each([
        ['no network', () => new NetworkError('Failed to fetch')],
        ['a 5xx', () => new ApiError(502, { detail: 'Bad Gateway' })],
    ])('%s: kept, said, and retried by the timer and by `online`', async (_, failure) => {
        const tick = watchTimer();
        idbStore.set('pending_shifts', [report('2026-08-10')]);
        const sync = vi.spyOn(foremanApi, 'syncShift').mockRejectedValue(failure());

        renderBook();

        await waitFor(() => expect(sync).toHaveBeenCalledTimes(1));
        expect(
            await screen.findByText(
                'Звіт за 10.08 збережено на цьому пристрої й ще не надіслано. Надішлеться сам, коли з’явиться мережа.',
            ),
        ).toBeInTheDocument();
        expect(queued()).toEqual([report('2026-08-10')]);

        await tick();
        await waitFor(() => expect(sync).toHaveBeenCalledTimes(2));

        act(() => {
            window.dispatchEvent(new Event('online'));
        });
        await waitFor(() => expect(sync).toHaveBeenCalledTimes(3));
        expect(queued()).toEqual([report('2026-08-10')]);
        expect(Sentry.captureException).not.toHaveBeenCalled();
    });

    it('a 401 waits for the next sign-in and is not reported', async () => {
        idbStore.set('pending_shifts', [report('2026-08-10')]);
        const sync = vi
            .spyOn(foremanApi, 'syncShift')
            .mockRejectedValue(new ApiError(401, { detail: 'Сесія завершилась' }));

        renderBook();

        await waitFor(() => expect(sync).toHaveBeenCalledTimes(1));
        expect(
            await screen.findByText(/Звіт за 10\.08 збережено на цьому пристрої/),
        ).toBeInTheDocument();
        expect(screen.queryByText(/Сервер не прийняв/)).toBeNull();
        expect(Sentry.captureException).not.toHaveBeenCalled();
    });
});

describe('a report the server refused is said, kept, and tried only on request', () => {
    it('keeps a refused report in the queue instead of discarding it', async () => {
        // Moved from useTabletCore.test.ts. The queue is attendance — what
        // payroll is built from. A 409 must not silently vanish.
        idbStore.set('pending_shifts', [report('2026-08-10')]);
        const sync = vi
            .spyOn(foremanApi, 'syncShift')
            .mockRejectedValue(new ApiError(409, { detail: 'Зміну вже експортовано' }));

        renderBook();

        await waitFor(() => expect(sync).toHaveBeenCalledTimes(1));
        await screen.findByText(/Сервер не прийняв/);
        expect(queued()).toEqual([report('2026-08-10')]);
    });

    it.each([
        [409, 'Зміну вже експортовано'],
        [422, 'Дата зміни поза допустимим періодом'],
    ])(
        'a %s is drawn with the server’s sentence, not retried by the timer, retried by the button',
        async (status, detail) => {
            const tick = watchTimer();
            idbStore.set('pending_shifts', [report('2026-08-10')]);
            const sync = vi
                .spyOn(foremanApi, 'syncShift')
                .mockRejectedValue(new ApiError(status, { detail }));
            const { invalidate } = renderBook();

            expect(
                await screen.findByText(`Сервер не прийняв збережений звіт за 10.08: ${detail}`),
            ).toBeInTheDocument();
            // The book drew the shift closed at the queueing; it must re-read it.
            expect(invalidate).toHaveBeenCalledWith({ queryKey: foremanKeys.currentShift() });

            await tick();
            await tick();
            act(() => {
                window.dispatchEvent(new Event('online'));
            });
            await settle();
            expect(sync).toHaveBeenCalledTimes(1);

            fireEvent.click(screen.getByRole('button', { name: 'Надіслати ще раз' }));
            await waitFor(() => expect(sync).toHaveBeenCalledTimes(2));
        },
    );

    it('a retried report that goes through is gone, with the date in the toast', async () => {
        idbStore.set('pending_shifts', [report('2026-08-10')]);
        const sync = vi
            .spyOn(foremanApi, 'syncShift')
            .mockRejectedValueOnce(new ApiError(409, { detail: 'Зміна зайнята' }))
            .mockResolvedValueOnce({ status: 'success' });

        renderBook();
        fireEvent.click(await screen.findByRole('button', { name: 'Надіслати ще раз' }));

        expect(await screen.findByText('Звіт за 10.08 надіслано')).toBeInTheDocument();
        expect(sync).toHaveBeenCalledTimes(2);
        await waitFor(() => expect(queued()).toEqual([]));
        expect(screen.queryByText(/Сервер не прийняв/)).toBeNull();
    });

    it('reports a refusal to Sentry once per report, however often it is retried', async () => {
        idbStore.set('pending_shifts', [report('2026-08-09'), report('2026-08-10')]);
        const sync = vi
            .spyOn(foremanApi, 'syncShift')
            .mockRejectedValue(new ApiError(409, { detail: 'Зміну вже здано' }));

        renderBook();
        await waitFor(() => expect(screen.getAllByText(/Сервер не прийняв/)).toHaveLength(2));
        expect(Sentry.captureException).toHaveBeenCalledTimes(2);

        fireEvent.click(screen.getAllByRole('button', { name: 'Надіслати ще раз' })[0]!);
        await waitFor(() => expect(sync).toHaveBeenCalledTimes(3));
        await screen.findAllByRole('button', { name: 'Надіслати ще раз' });
        await settle();
        expect(Sentry.captureException).toHaveBeenCalledTimes(2);
    });

    it('one refused report does not block the ones behind it', async () => {
        // Moved from useTabletCore.test.ts.
        idbStore.set('pending_shifts', [report('2026-08-09'), report('2026-08-10')]);
        const sync = vi
            .spyOn(foremanApi, 'syncShift')
            .mockRejectedValueOnce(new ApiError(403, { detail: 'Чужа зміна' }))
            .mockResolvedValueOnce({ status: 'success' });

        renderBook();

        await waitFor(() => {
            expect(sync).toHaveBeenCalledTimes(2);
            expect(queued()).toEqual([report('2026-08-09')]);
        });
    });
});

describe('a delivery', () => {
    it('removes the report, re-reads the shift and names the date', async () => {
        idbStore.set('pending_shifts', [report('2026-08-10')]);
        vi.spyOn(foremanApi, 'syncShift').mockResolvedValue({ status: 'success' });

        const { invalidate, container } = renderBook();

        expect(await screen.findByText('Звіт за 10.08 надіслано')).toBeInTheDocument();
        expect(queued()).toEqual([]);
        expect(invalidate).toHaveBeenCalledWith({ queryKey: foremanKeys.currentShift() });
        await waitFor(() => expect(container.querySelector('[data-offline-report]')).toBeNull());
    });

    it('overlapping sync triggers do not double-submit a report', async () => {
        // Moved from useTabletCore.test.ts. Mount, the timer and `online`
        // share one queue; one run at a time.
        idbStore.set('pending_shifts', [report('2026-08-10')]);
        let release!: () => void;
        const gate = new Promise<void>((resolve) => (release = resolve));
        const sync = vi.spyOn(foremanApi, 'syncShift').mockImplementation(async () => {
            await gate;
            return { status: 'success' };
        });

        renderBook();
        await waitFor(() => expect(sync).toHaveBeenCalledTimes(1));

        act(() => {
            window.dispatchEvent(new Event('online'));
        });
        release();

        await waitFor(() => expect(queued()).toEqual([]));
        expect(sync).toHaveBeenCalledTimes(1);
    });

    it('a report queued while another is being sent survives', async () => {
        // The old replay stored the list it had read before its awaits, so a
        // close made during a send lost its report.
        idbStore.set('pending_shifts', [report('2026-08-09')]);
        let release!: () => void;
        const gate = new Promise<void>((resolve) => (release = resolve));
        const sync = vi.spyOn(foremanApi, 'syncShift').mockImplementationOnce(async () => {
            await gate;
            return { status: 'success' };
        });
        sync.mockRejectedValue(new NetworkError('Failed to fetch'));

        renderBook();
        await waitFor(() => expect(sync).toHaveBeenCalledTimes(1));

        await act(() => enqueue(report('2026-08-10')));
        release();

        await waitFor(() => expect(queued()).toEqual([report('2026-08-10')]));
        expect(
            await screen.findByText(/Звіт за 10\.08 збережено на цьому пристрої/),
        ).toBeInTheDocument();
    });
});

describe('the notice', () => {
    it('draws nothing while the queue is empty', async () => {
        const { container } = renderBook();
        await settle();
        expect(container).toBeEmptyDOMElement();
    });

    it('says each of the three states in its own words', async () => {
        idbStore.set('pending_shifts', [
            report('2026-08-08'),
            report('2026-08-09', 'F-2'),
            report('2026-08-10'),
        ]);
        vi.spyOn(foremanApi, 'syncShift').mockImplementation((payload) =>
            Promise.reject(
                payload.shift_date === '2026-08-08'
                    ? new NetworkError('Failed to fetch')
                    : new ApiError(409, { detail: 'Зміну вже здано' }),
            ),
        );

        renderBook();

        const notice = await screen.findByRole('status');
        await within(notice).findByText(
            'Сервер не прийняв збережений звіт за 10.08: Зміну вже здано',
        );
        expect(
            within(notice).getByText(
                'Звіт за 08.08 збережено на цьому пристрої й ще не надіслано. Надішлеться сам, коли з’явиться мережа.',
            ),
        ).toBeInTheDocument();
        expect(
            within(notice).getByText(
                'На цьому пристрої є ненадісланий звіт іншого бригадира за 09.08. Він надішлеться, коли той бригадир відкриє тут свою панель.',
            ),
        ).toBeInTheDocument();
        // Only the refused own report carries the two buttons.
        expect(within(notice).getAllByRole('button')).toHaveLength(2);
        expect(within(notice).getByRole('button', { name: 'Надіслати ще раз' })).toBeVisible();
        expect(within(notice).getByRole('button', { name: 'Прибрати з пристрою' })).toBeVisible();
    });

    it('asks before removing, and a cancel removes nothing', async () => {
        idbStore.set('pending_shifts', [report('2026-08-10')]);
        vi.spyOn(foremanApi, 'syncShift').mockRejectedValue(
            new ApiError(409, { detail: 'Зміну вже здано' }),
        );

        renderBook();
        fireEvent.click(await screen.findByRole('button', { name: 'Прибрати з пристрою' }));

        const dialog = await screen.findByRole('dialog');
        expect(
            within(dialog).getByText('Прибрати звіт за 10.08 з цього пристрою?'),
        ).toBeInTheDocument();
        expect(
            within(dialog).getByText(
                'На сервері цього звіту немає. Якщо зміну за цей день уже здано інакше — нічого не втратиться; якщо ні — явку доведеться внести заново.',
            ),
        ).toBeInTheDocument();
        fireEvent.click(within(dialog).getByRole('button', { name: 'Скасувати' }));

        await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
        expect(queued()).toEqual([report('2026-08-10')]);
        expect(screen.getByText(/Сервер не прийняв/)).toBeInTheDocument();
    });

    it('a confirmed removal takes that report only', async () => {
        idbStore.set('pending_shifts', [
            report('2026-08-09', 'F-2'),
            report('2026-08-10'),
            report('2026-08-11'),
        ]);
        vi.spyOn(foremanApi, 'syncShift').mockImplementation((payload) =>
            Promise.reject(
                payload.shift_date === '2026-08-11'
                    ? new NetworkError('Failed to fetch')
                    : new ApiError(409, { detail: 'Зміну вже здано' }),
            ),
        );

        renderBook();
        fireEvent.click(await screen.findByRole('button', { name: 'Прибрати з пристрою' }));
        const dialog = await screen.findByRole('dialog');
        fireEvent.click(within(dialog).getByRole('button', { name: 'Прибрати звіт' }));

        await waitFor(() =>
            expect(queued()).toEqual([report('2026-08-09', 'F-2'), report('2026-08-11')]),
        );
        await waitFor(() => expect(screen.queryByText(/Сервер не прийняв/)).toBeNull());
        expect(screen.getByText(/іншого бригадира за 09\.08/)).toBeInTheDocument();
        expect(screen.getByText(/Звіт за 11\.08 збережено/)).toBeInTheDocument();
    });
});
