import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { doorApi, type DoorDay, type DoorImportResult, type DoorRow } from '@/api/door.api';
import { ToastProvider } from '@/components/ui';
import DoorTab from './DoorTab';

vi.mock('@/api/door.api', () => ({
    DOOR_IMPORT_MAX_BYTES: 5 * 1024 * 1024,
    doorApi: { getDay: vi.fn(), importExport: vi.fn(), downloadExcel: vi.fn() },
}));

const person = (over: Partial<DoorRow>): DoorRow => ({
    worker_id: 1,
    full_name: 'Бойко Олена',
    specialization: 'solder',
    post: 'Паяльщик',
    spec_order: 3,
    presence: null,
    mark: null,
    events: [],
    ...over,
});

const DAY: DoorDay = {
    day: '2026-10-16',
    is_today: false,
    rows: [
        person({
            worker_id: 2,
            full_name: 'Яковенко Іван',
            presence: {
                day: '2026-10-16',
                first_in: '2026-10-16T04:52:00Z',
                last_out: '2026-10-16T14:48:00Z',
                events_count: 2,
                span_minutes: 596,
                break_minutes: 70,
                net_minutes: 526,
                status: 'closed',
            },
            mark: { is_present: true, hours: 9, minutes: 0, absence_reason: null },
            events: [
                { at: '2026-10-16T04:52:00Z', direction: 'in', device: 'Вхід 1' },
                { at: '2026-10-16T14:48:00Z', direction: 'out', device: 'Вхід 1' },
            ],
        }),
        person({
            worker_id: 1,
            mark: { is_present: true, hours: 9, minutes: 0, absence_reason: null },
        }),
    ],
    unknown: [{ hik_person_id: 'P-77', events: 3, first_at: null, last_at: null }],
};

const PREVIEW: DoorImportResult = {
    rows: 12,
    unknown: 1,
    by_name: 0,
    ambiguous: 0,
    unreadable: 0,
    existing: 2,
    inserted: 0,
    dry_run: true,
    message: 'прочитано 12 рядків, не впізнано особу у 1, вже є 2',
};

function renderTab(canImport = true) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <DoorTab canImport={canImport} />
            </ToastProvider>
        </QueryClientProvider>,
    );
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('DoorTab («ХК-6»)', () => {
    it('lists people by post and surname with the door beside the mark', async () => {
        vi.mocked(doorApi.getDay).mockResolvedValue(DAY);
        renderTab();

        const table = (await screen.findAllByRole('table'))[0]!;
        const names = within(table)
            .getAllByRole('row')
            .slice(1)
            .map((row) => within(row).getAllByRole('cell')[0]!.textContent);
        // Same post, so the surname decides: `Бойко` before `Яковенко`.
        expect(names).toEqual(['Бойко Олена', 'Яковенко Іван']);

        const ivan = within(table).getByText('Яковенко Іван').closest('tr')!;
        expect(within(ivan).getByText('07:52')).toBeInTheDocument();
        expect(within(ivan).getByText('17:48')).toBeInTheDocument();
        expect(within(ivan).getByText('8 г 46 хв')).toBeInTheDocument();
        expect(within(ivan).getByText('відм. 9 г')).toBeInTheDocument();

        // The one terminal sees entries only, so `last_out` is the last entry:
        // the header names a pass, not a departure.
        const headers = within(table)
            .getAllByRole('columnheader')
            .map((cell) => cell.textContent);
        expect(headers).toContain('Останній прохід');
        expect(headers).not.toContain('Пішов');

        // Marked present, nothing at the door: the gap is flagged, not settled.
        const olena = within(table).getByText('Бойко Олена').closest('tr')!;
        expect(within(olena).getByText('подій немає')).toBeInTheDocument();

        expect(screen.getByText('Невідомі особи')).toBeInTheDocument();
        expect(screen.getByText('P-77')).toBeInTheDocument();
    });

    it('keeps every table inside its scrolling box at 375 px', async () => {
        // The review: the sr-only header is absolutely positioned, so a wrapper
        // without `relative` let it escape and widen the page.
        vi.mocked(doorApi.getDay).mockResolvedValue(DAY);
        renderTab();
        const tables = await screen.findAllByRole('table');
        expect(tables).toHaveLength(2);
        for (const table of tables) {
            const box = table.parentElement!;
            expect(box).toHaveClass('relative');
            expect(box).toHaveClass('overflow-x-auto');
        }
    });

    it('says an empty day in words', async () => {
        vi.mocked(doorApi.getDay).mockResolvedValue({ ...DAY, rows: [], unknown: [] });
        renderTab();
        expect(
            await screen.findByText('За 16.10.2026 подій з прохідної немає'),
        ).toBeInTheDocument();
    });

    it('imports in two presses: the dry run counts, the second writes', async () => {
        vi.mocked(doorApi.getDay).mockResolvedValue(DAY);
        vi.mocked(doorApi.importExport)
            .mockResolvedValueOnce(PREVIEW)
            .mockResolvedValueOnce({
                ...PREVIEW,
                dry_run: false,
                inserted: 10,
                message: 'прочитано 12 рядків; додано 10',
            });
        renderTab();

        const file = new File(['x'], 'events.xlsx');
        await userEvent.upload(
            await screen.findByLabelText('Вивантаження подій з порталу Hik-Connect'),
            file,
        );
        expect(doorApi.importExport).toHaveBeenLastCalledWith(file, true);
        expect(await screen.findByText(`У файлі: ${PREVIEW.message}`)).toBeInTheDocument();

        await userEvent.click(screen.getByRole('button', { name: 'Записати нових подій: 10' }));
        expect(doorApi.importExport).toHaveBeenLastCalledWith(file, false);
        expect(
            await screen.findByText('Останній імпорт: прочитано 12 рядків; додано 10'),
        ).toBeInTheDocument();
    });

    it('hides the import without the right', async () => {
        vi.mocked(doorApi.getDay).mockResolvedValue(DAY);
        renderTab(false);
        await screen.findByText('Невідомі особи');
        expect(
            screen.queryByRole('button', { name: 'Імпортувати вивантаження порталу' }),
        ).not.toBeInTheDocument();
    });
});
