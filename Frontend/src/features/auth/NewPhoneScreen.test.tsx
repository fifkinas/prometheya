/**
 * The waiting phone («СК-30»): every answer of the poll is its own screen, and a
 * poll that failed is never read as a refusal.
 */

import { onlineManager, QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { authApi } from '@/api/authService';
import { ApiError } from '@/api/client';
import { ToastProvider } from '@/components/ui';

import NewPhoneScreen, { NEW_PHONE_POLL_MS } from './NewPhoneScreen';

vi.mock('@/api/authService', () => ({
    authApi: { deviceStatus: vi.fn(), identify: vi.fn(), setFirstPassword: vi.fn() },
}));

const WAIT = {
    requestId: 'req-1',
    title: 'Новий телефон - потрібне підтвердження',
    line: 'Підтвердіть у Telegram: бот надіслав вам запит. Немає доступу - попросіть бригадира.',
};

const PENDING = {
    status: 'pending' as const,
    via: 'telegram' as const,
    title: WAIT.title,
    line: WAIT.line,
};

function renderScreen() {
    const onSignedIn = vi.fn();
    const onLeave = vi.fn();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
        <QueryClientProvider client={client}>
            <ToastProvider>
                <NewPhoneScreen wait={WAIT} onSignedIn={onSignedIn} onLeave={onLeave} />
            </ToastProvider>
        </QueryClientProvider>,
    );
    return { onSignedIn, onLeave };
}

/** Let the poll's promise and React settle, with the clock where it is. */
const settle = () => act(() => vi.advanceTimersByTimeAsync(0));
// The interval restarts when an answer lands, a few real milliseconds into the
// test (`shouldAdvanceTime`), so exactly one interval can stop just short of it.
const nextPoll = () => act(() => vi.advanceTimersByTimeAsync(NEW_PHONE_POLL_MS + 200));

beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.mocked(authApi.deviceStatus).mockReset();
});

afterEach(() => {
    vi.useRealTimers();
});

describe('NewPhoneScreen', () => {
    it('says the title and names the channel while the request waits', async () => {
        vi.mocked(authApi.deviceStatus).mockResolvedValue(PENDING);
        renderScreen();
        await settle();
        expect(screen.getByRole('heading', { name: WAIT.title })).toBeInTheDocument();
        expect(screen.getByText(WAIT.line)).toBeInTheDocument();
        expect(authApi.deviceStatus).toHaveBeenCalledWith('req-1');
    });

    it('offers the help that needs no sign-in, in a tab of its own («СК-55», E9)', async () => {
        vi.mocked(authApi.deviceStatus).mockResolvedValue(PENDING);
        renderScreen();
        await settle();
        const help = screen.getByRole('link', { name: 'Не входить - що робити?' });
        expect(help).toHaveAttribute('href', '/help');
        // The wait is held in memory: leaving this page would end it.
        expect(help).toHaveAttribute('target', '_blank');
    });

    it('asks again at the interval, and completes the login from the answer', async () => {
        const success = {
            status: 'success' as const,
            worker_id: '1042',
            worker_pk: 7,
            worker_name: 'Коваль Ірина',
            role: 'worker',
        };
        vi.mocked(authApi.deviceStatus)
            .mockResolvedValueOnce(PENDING)
            .mockResolvedValueOnce(success);
        const { onSignedIn } = renderScreen();
        await settle();
        expect(onSignedIn).not.toHaveBeenCalled();

        await nextPoll();
        expect(onSignedIn).toHaveBeenCalledWith(success);

        // A second poll after a yes would hear «expired»: the wait is over.
        const calls = vi.mocked(authApi.deviceStatus).mock.calls.length;
        await nextPoll();
        await nextPoll();
        expect(vi.mocked(authApi.deviceStatus).mock.calls.length).toBe(calls);
    });

    it('draws a refusal as a refusal, and stops asking', async () => {
        const detail =
            'Вхід з цього телефону відхилено. Якщо це помилка - зверніться до бригадира.';
        vi.mocked(authApi.deviceStatus).mockResolvedValue({ status: 'denied', detail });
        const { onLeave, onSignedIn } = renderScreen();
        await settle();

        expect(screen.getByRole('heading', { name: 'Вхід відхилено' })).toBeInTheDocument();
        expect(screen.getByText(detail)).toBeInTheDocument();
        expect(onSignedIn).not.toHaveBeenCalled();

        const calls = vi.mocked(authApi.deviceStatus).mock.calls.length;
        await nextPoll();
        expect(vi.mocked(authApi.deviceStatus).mock.calls.length).toBe(calls);

        await userEvent
            .setup({ advanceTimers: vi.advanceTimersByTime })
            .click(screen.getByRole('button', { name: 'Назад до входу' }));
        expect(onLeave).toHaveBeenCalledWith(false);
    });

    it('a code that died on a vouched phone says the next scan goes straight in', async () => {
        vi.mocked(authApi.deviceStatus).mockResolvedValue({
            status: 'expired',
            detail: 'Відскануйте код ще раз',
            trusted: true,
        });
        const { onLeave } = renderScreen();
        await settle();

        expect(screen.getByRole('heading', { name: 'Телефон підтверджено' })).toBeInTheDocument();
        expect(screen.getByText('Відскануйте код ще раз')).toBeInTheDocument();
        expect(screen.getByText(/наступне сканування одразу відкриє кабінет/)).toBeInTheDocument();

        await userEvent
            .setup({ advanceTimers: vi.advanceTimersByTime })
            .click(screen.getByRole('button', { name: 'Назад до входу' }));
        expect(onLeave).toHaveBeenCalledWith(true);
    });

    it('a request nobody answered in time promises nothing about the next scan', async () => {
        vi.mocked(authApi.deviceStatus).mockResolvedValue({
            status: 'expired',
            detail: 'Відскануйте код ще раз',
            trusted: false,
        });
        renderScreen();
        await settle();

        expect(screen.getByRole('heading', { name: 'Відскануйте код ще раз' })).toBeInTheDocument();
        expect(screen.queryByText(/одразу відкриє кабінет/)).toBeNull();
    });

    it('a dropped connection is its own screen and not a refusal, and the wait goes on', async () => {
        vi.mocked(authApi.deviceStatus)
            .mockRejectedValueOnce(new TypeError('Failed to fetch'))
            .mockResolvedValue(PENDING);
        renderScreen();
        await settle();

        expect(
            screen.getByRole('heading', { name: 'Немає відповіді від сервера' }),
        ).toBeInTheDocument();
        expect(screen.getByRole('alert')).toHaveTextContent("Немає зв'язку із сервером");
        expect(screen.getByText(/Це не відмова/)).toBeInTheDocument();
        expect(screen.queryByText('Вхід відхилено')).toBeNull();
        // Who confirms is still worth knowing while the Wi-Fi is down.
        expect(screen.getByText(WAIT.line)).toBeInTheDocument();

        await nextPoll();
        expect(screen.getByRole('heading', { name: WAIT.title })).toBeInTheDocument();
    });

    it('a browser that knows it is offline gets the same screen, not a silent wait', async () => {
        vi.mocked(authApi.deviceStatus).mockRejectedValue(new TypeError('Failed to fetch'));
        onlineManager.setOnline(false);
        try {
            renderScreen();
            await settle();
            expect(
                screen.getByRole('heading', { name: 'Немає відповіді від сервера' }),
            ).toBeInTheDocument();
        } finally {
            onlineManager.setOnline(true);
        }
    });

    it('a 429 on the poll says to wait, and is no refusal either', async () => {
        vi.mocked(authApi.deviceStatus).mockRejectedValue(new ApiError(429, { detail: '' }));
        renderScreen();
        await settle();

        expect(screen.getByRole('alert')).toHaveTextContent('Забагато запитів');
        expect(screen.queryByText('Вхід відхилено')).toBeNull();
    });
});
