/**
 * «Увімкнути ПК» on a PC row («ПГ-3a», P-168).
 *
 * What is pinned: every row says whether the PC can be switched on by the
 * network, in four states; a silent PC carries the button and a reason beside
 * it when it cannot work; a press shows no «Успішно!» — the row's own line
 * reads what was sent and then what came of it; a refusal is the server's
 * sentence and nothing is reported as done; and a payload from a server before
 * «ПГ-3a» still parses and draws no button.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { devicesApi, StationPcSchema, type StationPc } from '@/api/devices.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { stationPc } from '@/test/stationPcs';

import PcGroup from './PcGroup';
import { usePcActions } from './usePcActions';

vi.mock('@/api/staff.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/staff.api')>();
    return {
        ...actual,
        staffApi: { newEnrollmentCode: vi.fn(), revokePrintAgent: vi.fn(), testPrint: vi.fn() },
    };
});

vi.mock('@/api/devices.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/devices.api')>();
    return { ...actual, devicesApi: { wakePc: vi.fn(), renamePc: vi.fn() } };
});

vi.mock('@/api/production.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/production.api')>();
    return {
        ...actual,
        productionApi: {
            ...actual.productionApi,
            getTableDevices: vi.fn(() => Promise.reject(new Error('not in this file'))),
        },
    };
});

const WAKE = 'Увімкнути ПК';
const SENT = 'Сигнал надіслано о 22:15 - із сервера. ПК вмикається до двох хвилин.';

function Harness({ pc }: { pc: StationPc }) {
    const actions = usePcActions();
    return (
        <PcGroup pc={pc} actions={actions} onAttach={vi.fn()} pagesAvailable={null} tables={[]} />
    );
}

function renderRow(pc: StationPc) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    return { invalidate, ...render(<Harness pc={pc} />, { wrapper }) };
}

const silent = (over: Partial<StationPc> = {}) =>
    stationPc({ state: 'offline', agent_version: '1.2', wake_ready: 'armed', ...over });

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(devicesApi.wakePc).mockResolvedValue({ status: 'success' });
});

describe('the readiness line', () => {
    it.each([
        ['armed', 'Вмикання по мережі: готове'],
        ['off', 'Вмикання по мережі: не налаштоване'],
        ['unknown', 'Вмикання по мережі: невідомо - ПК цього не повідомив'],
        ['old_agent', 'Вмикання по мережі: невідомо - це показує агент від 1.2'],
    ] as const)('%s reads «%s»', (ready, text) => {
        renderRow(stationPc({ wake_ready: ready }));
        expect(screen.getByText(text)).toBeInTheDocument();
    });

    it('a server before «ПГ-3a» says nothing and draws no button', () => {
        renderRow(stationPc({ state: 'offline' }));
        expect(screen.queryByText(/Вмикання по мережі/)).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: WAKE })).not.toBeInTheDocument();
    });
});

describe('the button', () => {
    it('stands on a silent PC and not on one that is on-line', () => {
        const { unmount } = renderRow(stationPc({ wake_ready: 'armed' }));
        expect(screen.queryByRole('button', { name: WAKE })).not.toBeInTheDocument();
        unmount();

        renderRow(silent());
        expect(screen.getByRole('button', { name: WAKE })).toBeEnabled();
    });

    it('is disabled with the reason beside it where it cannot work', () => {
        const reason =
            'ПК «Збирання 1» ще не повідомляв свою мережеву адресу - перший раз його вмикають кнопкою на корпусі.';
        renderRow(silent({ wake_ready: 'old_agent', agent_version: '1.1', wake_blocked: reason }));

        const button = screen.getByRole('button', { name: WAKE });
        expect(button).toBeDisabled();
        expect(screen.getByText(reason)).toBeInTheDocument();
        expect(button).toHaveAccessibleDescription(reason);
    });

    it('a press says nothing in a toast and asks the page again', async () => {
        const user = userEvent.setup();
        const { invalidate } = renderRow(silent());

        await user.click(screen.getByRole('button', { name: WAKE }));

        expect(devicesApi.wakePc).toHaveBeenCalledWith(1);
        expect(invalidate).toHaveBeenCalled();
        expect(screen.queryByText(/Успішно/)).not.toBeInTheDocument();
    });

    it('a refused press says the sentence and reports nothing done', async () => {
        const refusal = 'Сигнал уже надіслано о 22:15 - зачекайте хвилину.';
        vi.mocked(devicesApi.wakePc).mockRejectedValue(new ApiError(409, { detail: refusal }));
        const user = userEvent.setup();
        renderRow(silent());

        await user.click(screen.getByRole('button', { name: WAKE }));

        expect(await screen.findByText(refusal)).toBeInTheDocument();
        expect(screen.queryByText(/Сигнал надіслано/)).not.toBeInTheDocument();
    });
});

describe('the row after a press', () => {
    it('reads what was sent while the PC has time to answer', () => {
        renderRow(
            silent({
                wake: {
                    at: '2026-11-27T22:15:00+02:00',
                    via: ['server'],
                    settled: false,
                    ok: false,
                    line: SENT,
                },
            }),
        );
        expect(screen.getByText(SENT)).toHaveAttribute('role', 'status');
    });

    it('settles to the PC answering, or to its silence with the repair', () => {
        const answered = "ПК «Збирання 1» на зв'язку з 22:16.";
        const { unmount } = renderRow(
            stationPc({
                wake_ready: 'armed',
                wake: {
                    at: '2026-11-27T22:15:00+02:00',
                    via: ['server'],
                    settled: true,
                    ok: true,
                    line: answered,
                },
            }),
        );
        expect(screen.getByText(answered)).toHaveClass('text-success');
        unmount();

        const silence =
            'ПК «Збирання 1» не відповів на сигнал о 22:15 - перевірте живлення і мережевий кабель.';
        renderRow(
            silent({
                wake: {
                    at: '2026-11-27T22:15:00+02:00',
                    via: ['server'],
                    settled: true,
                    ok: false,
                    line: silence,
                },
            }),
        );
        expect(screen.getByText(silence)).toHaveClass('text-danger');
    });
});

describe('the schema', () => {
    it('a PC without the three new fields still parses', () => {
        const old = { ...stationPc() } as Record<string, unknown>;
        delete old.wake_ready;
        delete old.wake;
        delete old.wake_blocked;
        expect(StationPcSchema.safeParse(old).success).toBe(true);
    });
});
