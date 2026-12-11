/**
 * The PC row's page line and «Перенести на стіл…» («О-4b» door 2).
 *
 * What is pinned: the row names the table the PC's page shows and how long
 * ago it beat, or says the page has not been seen; the Select offers every
 * active table but the current one; a sent move reads «надіслано» and locks
 * the field until the page reports its new table; Redis that cannot say where
 * the page is disables the move with that reason; and a refused move is the
 * server's sentence, never a silent nothing.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { devicesApi, type StationPage, type StationPc, type TableRef } from '@/api/devices.api';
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
    return { ...actual, devicesApi: { movePc: vi.fn(), renamePc: vi.fn(), bindPage: vi.fn() } };
});

// The table picker («Я-21») reads the tables with what stands on them; this
// file is about the PC's row, so that read is refused and the picker offers
// the tables «Пристрої» already knows.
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

const TABLES: TableRef[] = [
    { code: '1_2', label_uk: 'Складання 1' },
    { code: '1_3', label_uk: 'Складання 2' },
    { code: 'sold_1', label_uk: 'Паяння 1' },
];

function aPage(over: Partial<StationPage> = {}): StationPage {
    return {
        device_id: '0a1b2c3d4e5f6a7b',
        code: '1_2',
        label_uk: 'Складання 1',
        address: '192.168.0.245',
        seen_at: '2026-10-18T10:00:00+03:00',
        seconds_ago: 12,
        move_to: null,
        move_to_label: null,
        ...over,
    };
}

function Harness({ pc, available }: { pc: StationPc; available: boolean | null }) {
    const actions = usePcActions();
    return (
        <PcGroup
            pc={pc}
            actions={actions}
            onAttach={vi.fn()}
            pagesAvailable={available}
            tables={TABLES}
        />
    );
}

function renderRow(pc: StationPc, available: boolean | null = true) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    return render(<Harness pc={pc} available={available} />, { wrapper });
}

const MOVE = 'Перенести на стіл…';
const PUT = 'Поставити на стіл…';

/** The rows the picker offers once it opens, by their text. */
async function offered(user: ReturnType<typeof userEvent.setup>, label: string) {
    await user.click(screen.getByRole('combobox', { name: label }));
    const list = screen.getByRole('listbox', { name: label });
    return within(list)
        .getAllByRole('option')
        .map((option) => ({
            text: option.textContent,
            inactive: option.getAttribute('aria-disabled') === 'true',
        }));
}

async function pick(user: ReturnType<typeof userEvent.setup>, label: string, typed: string) {
    const field = screen.getByRole('combobox', { name: label });
    await user.click(field);
    await user.type(field, typed);
    await user.click(screen.getAllByRole('option')[0]!);
}

beforeEach(() => {
    vi.mocked(devicesApi.movePc).mockReset();
    vi.mocked(devicesApi.bindPage).mockReset();
});

describe('PcGroup: the page and its move', () => {
    it('names the table the page shows, and offers every table, its own one greyed', async () => {
        const user = userEvent.setup();
        renderRow(stationPc({ page: aPage() }));

        expect(
            screen.getByText('Сторінка: стіл «Складання 1», бачили 12 с тому'),
        ).toBeInTheDocument();
        const rows = await offered(user, MOVE);
        expect(rows.map((row) => row.inactive)).toEqual([true, false, false, true]);
        expect(rows[0]?.text).toContain('1_2 · Складання 1');
        expect(rows[0]?.text).toContain('Пристрій уже стоїть за цим столом.');
        expect(rows[1]?.text).toContain('1_3 · Складання 2');
        expect(rows[2]?.text).toContain('sold_1 · Паяння 1');
        expect(rows[3]?.text).toContain('Створити стіл…');
    });

    it('sends the move for the chosen table', async () => {
        vi.mocked(devicesApi.movePc).mockResolvedValue({ status: 'success' });
        const user = userEvent.setup();
        renderRow(stationPc({ page: aPage() }));

        await pick(user, MOVE, 'sold');

        expect(devicesApi.movePc).toHaveBeenCalledWith(1, 'sold_1', null);
    });

    it('reads «надіслано» and locks the field while a move is on its way', () => {
        renderRow(stationPc({ page: aPage({ move_to: 'sold_1', move_to_label: 'Паяння 1' }) }));

        expect(screen.getByRole('status')).toHaveTextContent(
            'Перенесення надіслано — сторінка перейде за хвилину',
        );
        expect(screen.getByLabelText(MOVE)).toBeDisabled();
        expect(screen.queryByRole('combobox', { name: MOVE })).toBeNull();
    });

    it('says the page was not seen, and moves nothing', () => {
        renderRow(stationPc({ page: null }));

        expect(
            screen.getByText('Сторінку не бачили понад 3 хв — ПК вимкнений або на іншій адресі'),
        ).toBeInTheDocument();
        expect(screen.getByLabelText(PUT)).toBeDisabled();
    });

    it('disables the move with the reason when Redis cannot say where the page is', () => {
        renderRow(stationPc({ page: null }), false);

        expect(screen.getByText('Стіл сторінки невідомий — Redis недоступний')).toBeInTheDocument();
        expect(screen.getByLabelText(PUT)).toBeDisabled();
    });

    it('shows the server sentence when the move is refused, and keeps the text', async () => {
        const refusal = 'Спершу звільніть стіл «Паяння 1», потім переносьте ПК.';
        vi.mocked(devicesApi.movePc).mockRejectedValue(new ApiError(409, { detail: refusal }));
        const user = userEvent.setup();
        renderRow(stationPc({ page: aPage() }));

        await pick(user, MOVE, 'sold');

        expect(await screen.findByText(refusal)).toBeInTheDocument();
        expect(screen.getByRole('combobox', { name: MOVE })).toHaveValue('sold');
    });

    it('says nothing about pages for a PC that never enrolled, or from an older server', () => {
        const { unmount } = renderRow(stationPc({ state: 'pending', page: null }));
        expect(screen.queryByLabelText(MOVE)).toBeNull();
        expect(screen.queryByLabelText(PUT)).toBeNull();
        unmount();
        renderRow(stationPc({ page: null }), null);
        expect(screen.queryByLabelText(MOVE)).toBeNull();
        expect(screen.queryByLabelText(PUT)).toBeNull();
    });
});

describe('PcGroup: a PC whose page knows no table yet («О-4c»)', () => {
    const unseated = () =>
        aPage({ code: null, label_uk: null, state_uk: 'ПК ще не знає свого столу' });

    it('says so instead of «not seen», and offers every table', async () => {
        const user = userEvent.setup();
        renderRow(stationPc({ page: unseated() }));

        expect(screen.getByText('ПК ще не знає свого столу, бачили 12 с тому')).toBeInTheDocument();
        expect(screen.queryByText(/Сторінку не бачили/)).toBeNull();
        const rows = await offered(user, PUT);
        expect(rows.map((row) => row.inactive)).toEqual([false, false, false, true]);
    });

    it('seats it at the chosen table', async () => {
        vi.mocked(devicesApi.movePc).mockResolvedValue({ status: 'success' });
        const user = userEvent.setup();
        renderRow(stationPc({ page: unseated() }));

        await pick(user, PUT, '12');

        expect(devicesApi.movePc).toHaveBeenCalledWith(1, '1_2', null);
    });
});

describe('PcGroup — a seated table that scans nothing («СК-26b»)', () => {
    const seated = (quiet_minutes: number | null, over: Partial<StationPage> = {}) =>
        aPage({
            seated: true,
            seated_since: '2026-10-30T09:00:00+02:00',
            last_scan_at: null,
            quiet_minutes,
            ...over,
        });

    it('names the minutes once a seated table has said nothing for 45', () => {
        renderRow(stationPc({ page: seated(48) }));

        const line = screen.getByText('сканів немає 48 хв');
        expect(line).toHaveClass('text-warning');
    });

    it('says nothing while the silence is shorter', () => {
        renderRow(stationPc({ page: seated(44) }));

        expect(screen.queryByText(/сканів немає/)).toBeNull();
    });

    it('says nothing for a free table, however long it has been quiet', () => {
        renderRow(stationPc({ page: aPage({ seated: false, quiet_minutes: null }) }));

        expect(screen.queryByText(/сканів немає/)).toBeNull();
    });

    it('leaves a page that does not beat to its own line', () => {
        renderRow(stationPc({ page: null }));

        expect(screen.getByText(/Сторінку не бачили/)).toBeInTheDocument();
        expect(screen.queryByText(/сканів немає/)).toBeNull();
    });

    it('reads an answer from before the field existed as nothing to say', () => {
        renderRow(stationPc({ page: aPage() }));

        expect(screen.queryByText(/сканів немає/)).toBeNull();
    });
});

describe('PcGroup — the outbox and the clock of the page («СК-20»)', () => {
    it('says how many scans the page still holds', () => {
        renderRow(stationPc({ page: aPage({ code: 'w1_0', outbox: 3 }) }));

        expect(screen.getByText('Стіл w1_0: 3 у черзі')).toBeInTheDocument();
    });

    it('says nothing once the queue is empty', () => {
        renderRow(stationPc({ page: aPage({ outbox: 0 }) }));

        expect(screen.queryByText(/у черзі/)).toBeNull();
    });

    it('names a clock more than two minutes off, either way', () => {
        renderRow(stationPc({ page: aPage({ clock_drift_seconds: -300 }) }));

        expect(screen.getByText('годинник розходиться з сервером на 5 хв')).toHaveClass(
            'text-warning',
        );
    });

    it('leaves a clock within two minutes alone', () => {
        renderRow(stationPc({ page: aPage({ clock_drift_seconds: 120 }) }));

        expect(screen.queryByText(/годинник/)).toBeNull();
    });
});

describe('PcGroup: the kiosk cookie bound to the table («СК-28»)', () => {
    const bindButton = () =>
        screen.queryByRole('button', { name: 'Закріпити за столом «Складання 1»' });

    it('says the PC is bound to the table it shows, and offers no bind', () => {
        renderRow(stationPc({ page: aPage({ bound_to: '1_2', bound_label: 'Складання 1' }) }));

        expect(screen.getByText('Закріплений за столом «Складання 1»')).toBeInTheDocument();
        expect(
            screen.queryByText('Не закріплений за столом — час стенда після збою не зараховується'),
        ).toBeNull();
        expect(bindButton()).toBeNull();
    });

    it('says what an unbound PC loses — a cookie bound elsewhere too — and binds it', async () => {
        vi.mocked(devicesApi.bindPage).mockResolvedValue({ status: 'success' });
        const user = userEvent.setup();
        renderRow(stationPc({ page: aPage({ bound_to: 'sold_1', bound_label: 'Паяння 1' }) }));

        expect(
            screen.getByText('Не закріплений за столом — час стенда після збою не зараховується'),
        ).toBeInTheDocument();
        await user.click(bindButton()!);

        expect(devicesApi.bindPage).toHaveBeenCalledWith('0a1b2c3d4e5f6a7b', {
            kiosk_id: null,
            code: '1_2',
        });
    });

    it('shows the server sentence when the bind is refused', async () => {
        const refusal = 'ПК уже закріплений за столом «Складання 1»';
        vi.mocked(devicesApi.bindPage).mockRejectedValue(new ApiError(422, { detail: refusal }));
        const user = userEvent.setup();
        renderRow(stationPc({ page: aPage() }));

        await user.click(bindButton()!);

        expect(await screen.findByText(refusal)).toBeInTheDocument();
    });

    it('reads «закріплення надіслано» while the bind is on its way', () => {
        renderRow(stationPc({ page: aPage({ move_to: '1_2', move_to_label: 'Складання 1' }) }));

        expect(screen.getByRole('status')).toHaveTextContent(
            'Закріплення надіслано — ПК закріпиться за хвилину',
        );
        expect(bindButton()).toBeNull();
    });

    it('says nothing about the bond for a page that knows no table', () => {
        renderRow(stationPc({ page: aPage({ code: null, label_uk: null }) }));

        expect(
            screen.queryByText('Не закріплений за столом — час стенда після збою не зараховується'),
        ).toBeNull();
        expect(screen.queryByRole('button', { name: /Закріпити за столом/ })).toBeNull();
    });
});

describe('PcGroup: the kiosk identity the admin compares («СК-29»)', () => {
    it('prints the first six characters of the identity under the address', () => {
        renderRow(stationPc({ page: aPage({ kiosk_id: 'k7Qx2mZpLw9' }) }));

        expect(screen.getByText('Пристрій k7Qx2m')).toBeInTheDocument();
    });

    it('names an old cookie and a page with no cookie in words', () => {
        const { unmount } = renderRow(
            stationPc({ page: aPage({ kiosk_id: 'legacy-0123456789abcdef' }) }),
        );
        expect(screen.getByText('Пристрій: старий кук')).toBeInTheDocument();
        unmount();

        renderRow(stationPc({ page: aPage({ kiosk_id: null }) }));
        expect(screen.getByText('Пристрій: без кука')).toBeInTheDocument();
    });

    it('sends the identity with the move, and the identity and the table with the bind', async () => {
        vi.mocked(devicesApi.movePc).mockResolvedValue({ status: 'success' });
        vi.mocked(devicesApi.bindPage).mockResolvedValue({ status: 'success' });
        const user = userEvent.setup();
        renderRow(stationPc({ page: aPage({ kiosk_id: 'k7Qx2mZpLw9' }) }));

        await pick(user, MOVE, 'sold');
        expect(devicesApi.movePc).toHaveBeenCalledWith(1, 'sold_1', 'k7Qx2mZpLw9');

        await user.click(screen.getByRole('button', { name: 'Закріпити за столом «Складання 1»' }));
        expect(devicesApi.bindPage).toHaveBeenCalledWith('0a1b2c3d4e5f6a7b', {
            kiosk_id: 'k7Qx2mZpLw9',
            code: '1_2',
        });
    });

    it('says the server sentence for a row that changed, and re-reads the row', async () => {
        const refusal =
            'Рядок ПК оновився — за цим номером тепер інший пристрій або інший стіл; перегляньте рядок і натисніть ще раз';
        vi.mocked(devicesApi.bindPage).mockRejectedValue(new ApiError(422, { detail: refusal }));
        const reread = vi.spyOn(QueryClient.prototype, 'invalidateQueries');
        const user = userEvent.setup();
        renderRow(stationPc({ page: aPage({ kiosk_id: 'k7Qx2mZpLw9' }) }));

        await user.click(screen.getByRole('button', { name: 'Закріпити за столом «Складання 1»' }));

        expect(await screen.findByText(refusal)).toBeInTheDocument();
        expect(reread).toHaveBeenCalled();
        reread.mockRestore();
    });
});
