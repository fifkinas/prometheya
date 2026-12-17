/**
 * «Повернути ПК» and the knock of a revoked PC («ПГ-2», P-168 D4).
 *
 * What is pinned: a revoked PC that is on and asking says so — the time and the
 * address of its last refused poll — and «Повернути ПК» is its first button; a
 * silent revoked PC says it is not on-line and keeps «Зареєструвати знову»
 * first; both carry the line about a key that may have left the plant; a press
 * shows no «Успішно!» and asks the list again; a refused press says the
 * server's sentence and the row stays revoked; and a payload from a server
 * before «ПГ-2» still parses. The same on «Пристрої» and «Принтери столів».
 * Addresses are made up (192.0.2.x).
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import {
    devicesApi,
    StationPcPrintersSchema,
    StationPcSchema,
    type StationPc,
} from '@/api/devices.api';
import { staffApi } from '@/api/staff.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { stationPc, stationPcPrinters } from '@/test/stationPcs';

import StationPrintersCard from '../printers/StationPrintersCard';
import PcGroup from './PcGroup';
import { usePcActions } from './usePcActions';

vi.mock('@/api/staff.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/staff.api')>();
    return {
        ...actual,
        staffApi: {
            newEnrollmentCode: vi.fn(),
            revokePrintAgent: vi.fn(),
            restorePrintAgent: vi.fn(),
            testPrint: vi.fn(),
        },
    };
});

vi.mock('@/api/devices.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/devices.api')>();
    return {
        ...actual,
        devicesApi: { wakePc: vi.fn(), renamePc: vi.fn(), getStationPrinters: vi.fn() },
    };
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

const RESTORE = 'Повернути ПК';
const REGISTER = 'Зареєструвати знову';
const KNOCKING =
    'Прибрано з системи 21.11. ПК увімкнений і просить доступ - востаннє о 21:52, адреса 192.0.2.45.';
const SILENT = "Прибрано з системи 21.11. ПК не на зв'язку.";
const CAUTION =
    'Якщо ключ цього ПК міг потрапити до чужих рук - не повертайте, а зареєструйте знову: це видасть новий ключ.';
const REFUSAL = 'Цей ПК не зареєстровано - видайте новий код.';

const REVOKED = {
    state: 'revoked' as const,
    revoked_at: '2026-11-21T14:54:00+02:00',
    revoked_by_name: 'Тест Директор',
};
const KNOCK = { at: '2026-11-27T21:52:00+02:00', ip: '192.0.2.45' };

function wrapper() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
    const Wrap = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    return { Wrap, invalidate };
}

function Harness({ pc }: { pc: StationPc }) {
    const actions = usePcActions();
    return (
        <PcGroup pc={pc} actions={actions} onAttach={vi.fn()} pagesAvailable={null} tables={[]} />
    );
}

function renderRow(pc: StationPc) {
    const { Wrap, invalidate } = wrapper();
    return { invalidate, ...render(<Harness pc={pc} />, { wrapper: Wrap }) };
}

/** The names of the row's buttons, in the order a person reads them. */
function buttonNames(): string[] {
    return screen.getAllByRole('button').map((b) => b.textContent ?? '');
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(staffApi.restorePrintAgent).mockResolvedValue({ status: 'success' });
});

describe('«Пристрої»: a revoked PC row', () => {
    it('that knocks says when and from where, and «Повернути ПК» is first', () => {
        // A «ПГ-3a» server draws «Увімкнути ПК» on a revoked row too; it stays second.
        renderRow(stationPc({ ...REVOKED, knock: KNOCK, wake_ready: 'armed' }));

        expect(screen.getByText(KNOCKING)).toBeInTheDocument();
        expect(screen.getByText(CAUTION)).toBeInTheDocument();
        const acts = [RESTORE, REGISTER, 'Увімкнути ПК'];
        const names = buttonNames().filter((n) => acts.includes(n));
        expect(names).toEqual([RESTORE, 'Увімкнути ПК', REGISTER]);
    });

    it('that is silent says so and keeps «Зареєструвати знову» first', () => {
        renderRow(stationPc({ ...REVOKED, knock: null }));

        expect(screen.getByText(SILENT)).toBeInTheDocument();
        expect(screen.queryByText(/просить доступ/)).not.toBeInTheDocument();
        expect(screen.getByText(CAUTION)).toBeInTheDocument();
        const names = buttonNames().filter((n) => n === RESTORE || n === REGISTER);
        expect(names).toEqual([REGISTER, RESTORE]);
    });

    it('a live PC has no «Повернути ПК» and no caution line', () => {
        renderRow(stationPc({ knock: KNOCK }));
        expect(screen.queryByRole('button', { name: RESTORE })).not.toBeInTheDocument();
        expect(screen.queryByText(CAUTION)).not.toBeInTheDocument();
    });

    it('a press asks nothing, says nothing in a toast and asks the list again', async () => {
        const user = userEvent.setup();
        const { invalidate } = renderRow(stationPc({ ...REVOKED, knock: KNOCK }));

        await user.click(screen.getByRole('button', { name: RESTORE }));

        expect(staffApi.restorePrintAgent).toHaveBeenCalledWith(1);
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
        expect(invalidate).toHaveBeenCalled();
        expect(screen.queryByText(/Успішно/)).not.toBeInTheDocument();
    });

    it('a refused press says the server’s sentence and the row stays revoked', async () => {
        vi.mocked(staffApi.restorePrintAgent).mockRejectedValue(
            new ApiError(409, { detail: REFUSAL }),
        );
        const user = userEvent.setup();
        const { invalidate } = renderRow(stationPc({ ...REVOKED, knock: KNOCK }));

        await user.click(screen.getByRole('button', { name: RESTORE }));

        expect(await screen.findByText(REFUSAL)).toBeInTheDocument();
        expect(invalidate).not.toHaveBeenCalled();
        expect(screen.getByText(KNOCKING)).toBeInTheDocument();
        expect(screen.getByRole('button', { name: RESTORE })).toBeEnabled();
    });
});

describe('«Принтери столів»: a revoked PC', () => {
    it('that knocks carries the same sentence and «Повернути ПК» first', async () => {
        vi.mocked(devicesApi.getStationPrinters).mockResolvedValue({
            pcs: [stationPcPrinters({ ...REVOKED, knock: KNOCK })],
            cards_without_pc: [],
        });
        const { Wrap } = wrapper();
        render(<StationPrintersCard />, { wrapper: Wrap });

        expect(await screen.findByText(KNOCKING)).toBeInTheDocument();
        expect(screen.getByText(CAUTION)).toBeInTheDocument();
        const names = buttonNames().filter((n) => n === RESTORE || n === REGISTER);
        expect(names).toEqual([RESTORE, REGISTER]);
    });

    it('that is silent says it is not on-line, and a press is sent', async () => {
        vi.mocked(devicesApi.getStationPrinters).mockResolvedValue({
            pcs: [stationPcPrinters({ ...REVOKED })],
            cards_without_pc: [],
        });
        const { Wrap } = wrapper();
        render(<StationPrintersCard />, { wrapper: Wrap });
        const user = userEvent.setup();

        expect(await screen.findByText(SILENT)).toBeInTheDocument();
        const names = buttonNames().filter((n) => n === RESTORE || n === REGISTER);
        expect(names).toEqual([REGISTER, RESTORE]);
        await user.click(screen.getByRole('button', { name: RESTORE }));
        expect(staffApi.restorePrintAgent).toHaveBeenCalledWith(1);
    });
});

describe('the schema', () => {
    it('a PC without the knock still parses, on both lists', () => {
        const old = { ...stationPc() } as Record<string, unknown>;
        delete old.knock;
        expect(StationPcSchema.safeParse(old).success).toBe(true);
        const printers = { ...stationPcPrinters() } as Record<string, unknown>;
        delete printers.knock;
        expect(StationPcPrintersSchema.safeParse(printers).success).toBe(true);
    });

    it('a knock is read as it is sent', () => {
        const parsed = StationPcSchema.parse({ ...stationPc(), ...REVOKED, knock: KNOCK });
        expect(parsed.knock).toEqual(KNOCK);
    });
});
