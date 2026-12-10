import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { TableTab } from './TableTab';
import { authApi, type MyProduction, type MyTable } from '@/api/authService';
import { ApiError } from '@/api/client';
import {
    productionApi,
    type CreateUnitsResult,
    type StationBattery,
    type TablePrinter,
} from '@/api/production.api';
import { authKeys, productionKeys } from '@/api/queryKeys';
import { makeLabelRun } from '@/features/production/labelRunFixtures';
import { todayKyivISO } from '@/lib/date';

/**
 * «Стіл»: the tab that puts a printer an arm's length from the person («М-5»).
 *
 * Three things here are worth a test and the rest is layout. The pack that
 * prints must be the one on screen — a phone that prints somebody else's
 * article writes a serial onto the wrong pack, and nothing downstream can tell.
 * A run that came out half-printed must be finished as ONE run: k reprints
 * would put k «Передрук» rows into this person's own scan list for labels that
 * never existed. And a table that is not an assembly bench must not be handed
 * a form it cannot use — a welder has no print route at all, so the refusal
 * would arrive only after he pressed.
 */

vi.mock('@/api/authService', () => ({
    authApi: { getMyProduction: vi.fn() },
}));

vi.mock('@/api/production.api', () => ({
    productionApi: {
        getMyTableBatteries: vi.fn(),
        createMyTableUnits: vi.fn(),
        finishMyTableRun: vi.fn(),
        reprintMyTableUnit: vi.fn(),
        release: vi.fn(),
        getMyTableRun: vi.fn(),
        getMyTableLabelRun: vi.fn(),
        stopMyTableRun: vi.fn(),
        continueMyTableRun: vi.fn(),
        closeMyTableRun: vi.fn(),
        getMyTableLabels: vi.fn(),
        searchMyTableLabels: vi.fn(),
    },
}));

const ONLINE: TablePrinter = {
    label_uk: 'Принтер столу «Складання 1»',
    own: true,
    state: 'ok',
    detail: null,
    last_seen_at: '2026-09-17T09:59:40+03:00',
};

const CURRENT = {
    id: 5,
    name: 'PRO-6S3P-21700-EVE50E-01',
    display_name: null,
    norm: 12,
    norm_weld: null,
};

const PACKS: StationBattery[] = [
    {
        id: '5',
        name: 'PRO-6S3P-21700-EVE50E-01',
        norm: 12,
        weight: null,
        manufacturer: 'EVE',
        cell_code: 'EVE50E',
        display_name: null,
        norm_weld: null,
    },
    {
        id: '9',
        name: 'PRO-8S4P-21700-50S-01',
        norm: 9,
        weight: null,
        manufacturer: 'EVE',
        cell_code: '50S',
        display_name: null,
        norm_weld: null,
    },
];

function table(over: Partial<MyTable> = {}): MyTable {
    return {
        binding: {
            workplace: {
                id: 1,
                code: '1_2',
                station_kind: 'assembly',
                label_uk: 'Складання 1',
                is_active: true,
                first_on_at: null,
                can_delete: false,
                allowed_posts: null,
            },
            allowed_posts_labels: [],
            bound_at: '2026-09-17T07:12:00+03:00',
            moved_from: null,
        },
        printer: ONLINE,
        current_battery: CURRENT,
        orders_only: false,
        ...over,
    };
}

function run(over: Partial<CreateUnitsResult> = {}): CreateUnitsResult {
    return {
        units: [{ serial: '0000000001' }, { serial: '0000000002' }, { serial: '0000000003' }],
        battery: CURRENT,
        run_id: 77,
        printer_label: 'Принтер столу «Складання 1»',
        printed: ['0000000001', '0000000002', '0000000003'],
        unprinted: [],
        detail: null,
        ...over,
    };
}

function day(over: Partial<MyProduction> = {}): MyProduction {
    return {
        date: '2026-09-17',
        counts: {
            printed: 0,
            assembled: 0,
            welded: 2,
            soldered: 0,
            tested_ok: 0,
            tested_defect: 0,
        },
        printed_by_battery: [],
        labels: {
            printed: 0,
            scanned: 0,
            discarded: 0,
            erased: 0,
            unused: 0,
            unused_serials: [],
        },
        events: [
            {
                serial: '0000000041',
                battery_name: 'PRO-6S3P-21700-EVE50E-01',
                stage: 'welded',
                workplace_code: '2_1',
                scanned_at: '2026-09-17T08:20:00+03:00',
                defect_reason: null,
                defect_stage: null,
            },
            {
                serial: '0000000042',
                battery_name: 'PRO-6S3P-21700-EVE50E-01',
                stage: 'welded',
                workplace_code: '3_3',
                scanned_at: '2026-09-17T08:41:00+03:00',
                defect_reason: null,
                defect_stage: null,
            },
        ],
        norm: { percent: null, without_norm: 0, source: 'scans', tasks: [] },
        ...over,
    };
}

function renderTab(value: MyTable = table(), onReleased = vi.fn()) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const view = render(
        <QueryClientProvider client={queryClient}>
            <TableTab table={value} onReleased={onReleased} />
        </QueryClientProvider>,
    );
    return { ...view, onReleased, queryClient };
}

describe('TableTab', () => {
    beforeEach(() => {
        // Counts, not only implementations: two of these assertions are that a
        // call did NOT happen, and a tally carried over from the test before
        // would make them pass or fail for the wrong reason.
        vi.clearAllMocks();
        vi.mocked(productionApi.getMyTableBatteries).mockResolvedValue(PACKS);
        vi.mocked(productionApi.createMyTableUnits).mockResolvedValue(run());
        vi.mocked(productionApi.finishMyTableRun).mockReset();
        vi.mocked(productionApi.reprintMyTableUnit).mockReset();
        vi.mocked(productionApi.release).mockResolvedValue(undefined as never);
        vi.mocked(authApi.getMyProduction).mockResolvedValue(day());
        // «ДР-6»: a server from before the pane read — F7, the phone's own run.
        vi.mocked(productionApi.getMyTableLabels).mockRejectedValue(new ApiError(404, null));
        // «ДР-2»: the table's unfinished run, read on opening — none here.
        vi.mocked(productionApi.getMyTableRun).mockResolvedValue(null);
    });

    it('keeps the article list through a failed refetch, says so without red, and still prints', async () => {
        const { queryClient } = renderTab();
        const print = await screen.findByRole('button', { name: 'Друкувати 1 етикетки' });
        expect(await screen.findByText('Батарея')).toBeInTheDocument();

        vi.mocked(productionApi.getMyTableBatteries).mockRejectedValue(new ApiError(502, null));
        await queryClient.refetchQueries({ queryKey: productionKeys.batteries() });

        const line = await screen.findByText(/Список батарей не оновився, показано останній/);
        expect(line).toHaveAttribute('role', 'status');
        expect(line).not.toHaveClass('text-danger');
        expect(screen.getByText('Батарея')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Завантажити ще раз' })).toBeInTheDocument();

        await userEvent.click(print);
        await waitFor(() => expect(productionApi.createMyTableUnits).toHaveBeenCalledWith(5, 1));
    });

    it('says an article list that could not be read at all, with the way to try again', async () => {
        vi.mocked(productionApi.getMyTableBatteries).mockRejectedValue(new ApiError(502, null));
        renderTab();

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Сервер тимчасово не відповідає',
        );
        expect(screen.getByRole('button', { name: 'Завантажити ще раз' })).toBeInTheDocument();
    });

    it('prints the pack the plant is on, one label, without a pick', async () => {
        renderTab();

        // The default is the point: the assembler's ordinary run is one label
        // of the current article, so the button is pressable on arrival.
        const print = await screen.findByRole('button', { name: 'Друкувати 1 етикетки' });
        await userEvent.click(print);

        await waitFor(() => expect(productionApi.createMyTableUnits).toHaveBeenCalledWith(5, 1));
    });

    it('prints the pack picked by hand, in the number typed beside it', async () => {
        renderTab();

        await userEvent.click(await screen.findByRole('button', { name: 'PRO-8S4P-21700-50S-01' }));
        const quantity = screen.getByLabelText('Кількість етикеток');
        await userEvent.clear(quantity);
        await userEvent.type(quantity, '4');
        await userEvent.click(screen.getByRole('button', { name: 'Друкувати 4 етикеток' }));

        await waitFor(() => expect(productionApi.createMyTableUnits).toHaveBeenCalledWith(9, 4));
    });

    it('refuses a run longer than the roll before anything is asked of the server', async () => {
        renderTab();

        const quantity = await screen.findByLabelText('Кількість етикеток');
        await userEvent.clear(quantity);
        await userEvent.type(quantity, '250');

        expect(await screen.findByRole('alert')).toHaveTextContent(
            'Не більше 200 етикеток за раз.',
        );
        expect(screen.getByRole('button', { name: 'Друкувати етикетки' })).toBeDisabled();
        expect(productionApi.createMyTableUnits).not.toHaveBeenCalled();
    });

    it("holds the server's refusal under the button that caused it", async () => {
        vi.mocked(productionApi.createMyTableUnits).mockRejectedValue(
            new Error(
                "Принтер столу «Складання 1» не на зв'язку (востаннє о 09:12). " +
                    'Перевірте, чи увімкнений ПК столу і принтер.',
            ),
        );
        renderTab();

        await userEvent.click(await screen.findByRole('button', { name: 'Друкувати 1 етикетки' }));

        // In place and not a toast: this sentence names a cable and a roll, and
        // a person standing at the bench has to be able to read it twice.
        const refusal = await screen.findByRole('alert');
        expect(refusal).toHaveTextContent('Перевірте, чи увімкнений ПК столу і принтер.');
    });

    it('finishes a half-printed run as one run, never as a reprint per label', async () => {
        vi.mocked(productionApi.createMyTableUnits).mockResolvedValue(
            run({
                printed: ['0000000001'],
                unprinted: ['0000000002', '0000000003'],
                detail:
                    'Надруковано 1 із 3. Принтер перестав відповідати після етикетки № 1. ' +
                    'Натисніть «Надрукувати решту», коли принтер відповість.',
            }),
        );
        vi.mocked(productionApi.finishMyTableRun).mockResolvedValue({
            run_id: 78,
            printer_label: 'Принтер столу «Складання 1»',
            printed: ['0000000002', '0000000003'],
            unprinted: [],
            detail: null,
        });
        renderTab();

        await userEvent.click(await screen.findByRole('button', { name: 'Друкувати 1 етикетки' }));
        const rest = await screen.findByRole('button', { name: 'Надрукувати решту' });
        expect(screen.getByText(/Надруковано 1 із 3/)).toBeInTheDocument();

        await userEvent.click(rest);

        await waitFor(() => expect(productionApi.finishMyTableRun).toHaveBeenCalledWith(77));
        expect(productionApi.finishMyTableRun).toHaveBeenCalledTimes(1);
        // A label that never came out has nothing to reprint, and k «Передрук»
        // rows would tell this person they printed it twice.
        expect(productionApi.reprintMyTableUnit).not.toHaveBeenCalled();
        expect(await screen.findByText('Решту надруковано.')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Надрукувати решту' })).toBeNull();
    });

    it('reprints one serial when the label that came out was damaged', async () => {
        vi.mocked(productionApi.reprintMyTableUnit).mockResolvedValue({
            serial: '0000000002',
            run_id: 79,
            printer_label: 'Принтер столу «Складання 1»',
            printed: ['0000000002'],
            unprinted: [],
            detail: null,
        });
        renderTab();

        await userEvent.click(await screen.findByRole('button', { name: 'Друкувати 1 етикетки' }));
        await userEvent.click(
            await screen.findByRole('button', { name: 'Передрукувати №\u00a02' }),
        );

        await waitFor(() =>
            expect(productionApi.reprintMyTableUnit).toHaveBeenCalledWith('0000000002'),
        );
        expect(
            await screen.findByText('Надіслано ще раз: Принтер столу «Складання 1»'),
        ).toBeInTheDocument();
    });

    it('names the machine the paper comes out of, in the words the server chose', async () => {
        renderTab(
            table({
                printer: {
                    ...ONLINE,
                    state: 'agent_offline',
                    detail: "Принтер столу «Складання 1» не на зв'язку (востаннє о 09:12).",
                },
            }),
        );

        expect(
            await screen.findByText(
                "Принтер столу «Складання 1» не на зв'язку (востаннє о 09:12).",
            ),
        ).toBeInTheDocument();
    });

    it('draws the longest not-ready sentence whole, never clamped («ПГ-1»)', async () => {
        const longest =
            'Принтер столу «Складання 1» не друкує: ПК столу «Збирання 1_1 біля вікна» прибрано з системи 21.11. Покличте адміністратора: Панель → Пристрої → ПК «Збирання 1_1 біля вікна» → «Зареєструвати знову».';
        renderTab(
            table({
                printer: {
                    ...ONLINE,
                    state: 'agent_offline',
                    detail: longest,
                    short: 'Принтер: ПК прибрано з системи',
                },
            }),
        );

        const line = await screen.findByText(longest);
        expect(line.className).not.toMatch(/truncate|line-clamp|text-ellipsis|(^|\s)h-\[|max-h-/);
        // The phone gives the whole sentence, not the strip's short form.
        expect(screen.queryByText('Принтер: ПК прибрано з системи')).toBeNull();
    });

    it('gives a welder their own scans at this table and no print form', async () => {
        renderTab(
            table({
                binding: {
                    workplace: {
                        id: 4,
                        code: '2_1',
                        station_kind: 'welding',
                        label_uk: 'Зварювання 1',
                        is_active: true,
                        first_on_at: null,
                        can_delete: false,
                        allowed_posts: null,
                    },
                    allowed_posts_labels: [],
                    bound_at: '2026-09-17T07:05:00+03:00',
                    moved_from: null,
                },
                printer: null,
            }),
        );

        expect(await screen.findByText('№ 41')).toBeInTheDocument();
        // The other scan of the same day belongs to another bench: this block
        // answers «що я зробив ТУТ», and mixing the two makes the figure
        // useless to the person checking their own stand.
        expect(screen.queryByText('№ 42')).toBeNull();
        expect(screen.queryByRole('button', { name: /Друкувати/ })).toBeNull();
        expect(productionApi.getMyTableBatteries).not.toHaveBeenCalled();
    });

    it('keeps a welder’s scans through a failed refetch, and says so without red', async () => {
        const { queryClient } = renderTab(
            table({
                binding: {
                    workplace: {
                        id: 4,
                        code: '2_1',
                        station_kind: 'welding',
                        label_uk: 'Зварювання 1',
                        is_active: true,
                        first_on_at: null,
                        can_delete: false,
                        allowed_posts: null,
                    },
                    allowed_posts_labels: [],
                    bound_at: '2026-09-17T07:05:00+03:00',
                    moved_from: null,
                },
                printer: null,
            }),
        );
        expect(await screen.findByText('№ 41')).toBeInTheDocument();

        vi.mocked(authApi.getMyProduction).mockRejectedValue(new ApiError(502, null));
        await queryClient.refetchQueries({ queryKey: authKeys.myProduction(todayKyivISO()) });

        const line = await screen.findByText(/Сканування не оновилися, показано останні/);
        expect(line).toHaveAttribute('role', 'status');
        expect(screen.getByText('№ 41')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Завантажити ще раз' })).toBeInTheDocument();
    });

    it('never draws the last person’s scans for the next one on a table screen', async () => {
        const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        const seatedAt = (seatedWorkerId: number) => (
            <QueryClientProvider client={queryClient}>
                <TableTab
                    table={table({
                        binding: {
                            workplace: {
                                id: 4,
                                code: '2_1',
                                station_kind: 'welding',
                                label_uk: 'Зварювання 1',
                                is_active: true,
                                first_on_at: null,
                                can_delete: false,
                                allowed_posts: null,
                            },
                            allowed_posts_labels: [],
                            bound_at: '2026-09-17T07:05:00+03:00',
                            moved_from: null,
                        },
                        printer: null,
                    })}
                    onReleased={vi.fn()}
                    atStation
                    seatedWorkerId={seatedWorkerId}
                />
            </QueryClientProvider>
        );
        const first = render(seatedAt(51));
        expect(await screen.findByText('№ 41')).toBeInTheDocument();
        first.unmount();

        // No logout runs between two people at one table, so the first person's
        // answer is still in the cache when the second person's read fails.
        vi.mocked(authApi.getMyProduction).mockRejectedValue(new ApiError(502, null));
        render(seatedAt(52));

        expect(
            await screen.findByRole('button', { name: 'Завантажити ще раз' }),
        ).toBeInTheDocument();
        expect(screen.queryByText('№ 41')).toBeNull();
        expect(screen.queryByText(/показано останні/)).toBeNull();
    });

    it('sends the run to the table tablet when the plant prints only for an order', async () => {
        renderTab(table({ orders_only: true }));

        // The form would only ever earn «Друк лише за замовленням» after the
        // tap: the phone's run carries no order. So the card says where the
        // run is picked, and no list of batteries is asked for.
        expect(
            await screen.findByText('Друк за замовленням — на планшеті столу'),
        ).toBeInTheDocument();
        expect(screen.getByText(/на вкладці «За замовленням»/)).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Друкувати/ })).toBeNull();
        expect(screen.queryByLabelText('Кількість етикеток')).toBeNull();
        expect(productionApi.getMyTableBatteries).not.toHaveBeenCalled();
    });

    it('on the table screen itself, points under the cabinet instead of at a tablet', async () => {
        const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        render(
            <QueryClientProvider client={queryClient}>
                <TableTab table={table({ orders_only: true })} onReleased={vi.fn()} atStation />
            </QueryClientProvider>,
        );

        expect(await screen.findByText('Друк — лише за замовленням')).toBeInTheDocument();
        expect(screen.getByText(/Закрийте кабінет/)).toBeInTheDocument();
        expect(screen.queryByText(/на планшеті столу/)).toBeNull();
    });

    it('says which table the person was moved off, and keeps saying it', async () => {
        const seated = table();
        renderTab(
            table({
                binding: {
                    ...seated.binding!,
                    moved_from: { code: '1_1', label_uk: 'Складання 2' },
                },
            }),
        );

        // A notice, not a toast: the bind screen hands the person straight to
        // the cabinet, so a three-second toast would expire in transit.
        expect(await screen.findByRole('status')).toHaveTextContent(
            'Вас переміщено зі столу «Складання 2».',
        );
    });

    it('tells the cabinet when the table is let go', async () => {
        const { onReleased } = renderTab();

        await userEvent.click(await screen.findByRole('button', { name: 'Звільнити стіл' }));

        await waitFor(() => expect(productionApi.release).toHaveBeenCalled());
        await waitFor(() => expect(onReleased).toHaveBeenCalled());
    });
    it('says which posts the table was narrowed to', async () => {
        // The restriction is decided in the panel or on the foreman's phone,
        // and this is where the person standing at the bench finds out about
        // it — in the dictionary's words, which is why the server sends the
        // labels rather than the codes.
        const seated = table();
        renderTab(
            table({
                binding: {
                    ...seated.binding!,
                    allowed_posts_labels: ['Зварник', 'Паяльник'],
                },
            }),
        );

        expect(
            await screen.findByText('Стіл відкрито для: Зварник, Паяльник.'),
        ).toBeInTheDocument();
    });

    it('says nothing about access at a table that admits everyone', async () => {
        // Most tables are open, and «Стіл відкрито для: усіх» on every screen
        // in the plant is a line nobody reads.
        renderTab();

        expect(await screen.findByText('Складання 1')).toBeInTheDocument();
        expect(screen.queryByText(/Стіл відкрито для/)).toBeNull();
    });
});

describe('the phone’s run card («ДР-2»)', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(productionApi.getMyTableBatteries).mockResolvedValue(PACKS);
        vi.mocked(authApi.getMyProduction).mockResolvedValue(day());
    });

    it('draws the table’s printing run in place of the form and stops it', async () => {
        const printing = makeLabelRun(['printed', 'sent', 'queued'], {
            printer_label: 'Принтер столу «Складання 1»',
        });
        vi.mocked(productionApi.getMyTableRun).mockResolvedValue(printing);
        vi.mocked(productionApi.getMyTableLabelRun).mockResolvedValue(printing);
        vi.mocked(productionApi.stopMyTableRun).mockResolvedValue(
            makeLabelRun(['printed', 'unconfirmed', 'queued'], { state: 'stopped' }),
        );
        const user = userEvent.setup();
        renderTab();

        expect(await screen.findByRole('heading', { name: 'Друкується' })).toBeInTheDocument();
        expect(screen.getByText('1 із 3 · залишилось 2')).toBeInTheDocument();
        // The table decides its run before it prints another.
        expect(screen.queryByRole('button', { name: /^Друкувати/ })).not.toBeInTheDocument();

        await user.click(screen.getByRole('button', { name: 'Зупинити друк' }));

        expect(productionApi.stopMyTableRun).toHaveBeenCalledWith(501);
        expect(await screen.findByText('Наклейка № 6232 вийшла цілою?')).toBeInTheDocument();
    });

    it('answers the stopped run’s question and continues the same run', async () => {
        const stopped = makeLabelRun(['printed', 'unconfirmed', 'queued'], {
            state: 'stopped',
            stop_detail: 'Принтер столу повідомляє про папір або кришку.',
        });
        vi.mocked(productionApi.getMyTableRun).mockResolvedValue(stopped);
        vi.mocked(productionApi.getMyTableLabelRun).mockResolvedValue(stopped);
        vi.mocked(productionApi.continueMyTableRun).mockResolvedValue(
            makeLabelRun(['printed', 'printed', 'sent']),
        );
        const user = userEvent.setup();
        renderTab();

        expect(
            await screen.findByRole('heading', { name: /^Друк зупинився на №\s6232$/ }),
        ).toBeInTheDocument();
        expect(
            screen.getByText('Принтер столу повідомляє про папір або кришку.'),
        ).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Не друкувати решту (2)' })).toBeEnabled();

        await user.click(screen.getByRole('button', { name: 'Так, ціла' }));
        await user.click(screen.getByRole('button', { name: 'Продовжити друк: ще 1' }));

        expect(productionApi.continueMyTableRun).toHaveBeenCalledWith(501, true);
        expect(productionApi.createMyTableUnits).not.toHaveBeenCalled();
        expect(await screen.findByRole('heading', { name: 'Друкується' })).toBeInTheDocument();
    });

    it('reads the table’s labels again the moment the followed run finishes', async () => {
        // The «Передрукувати» list was read while the run printed; the poll
        // that sees it done is when its every label is on the server.
        const printing = makeLabelRun(['printed', 'sent']);
        vi.mocked(productionApi.getMyTableRun).mockResolvedValue(printing);
        vi.mocked(productionApi.getMyTableLabelRun)
            .mockResolvedValueOnce(printing)
            .mockResolvedValue(makeLabelRun(['printed', 'printed'], { state: 'done' }));
        vi.mocked(productionApi.getMyTableLabels).mockRejectedValue(new ApiError(404, null));
        renderTab();

        expect(await screen.findByRole('heading', { name: 'Друкується' })).toBeInTheDocument();
        const readsWhilePrinting = vi.mocked(productionApi.getMyTableLabels).mock.calls.length;
        expect(
            await screen.findByRole('heading', { name: 'Надруковано 2 із 2' }, { timeout: 4000 }),
        ).toBeInTheDocument();
        await waitFor(() =>
            expect(vi.mocked(productionApi.getMyTableLabels).mock.calls.length).toBeGreaterThan(
                readsWhilePrinting,
            ),
        );
    });

    it('a refused close is not shown as closed', async () => {
        const stopped = makeLabelRun(['printed', 'unconfirmed', 'queued'], { state: 'stopped' });
        vi.mocked(productionApi.getMyTableRun).mockResolvedValue(stopped);
        vi.mocked(productionApi.getMyTableLabelRun).mockResolvedValue(stopped);
        vi.mocked(productionApi.closeMyTableRun).mockRejectedValue(
            new ApiError(409, { detail: 'Цей запуск уже закрито.' }),
        );
        const user = userEvent.setup();
        renderTab();

        await user.click(await screen.findByRole('button', { name: 'Не друкувати решту (2)' }));

        expect(await screen.findByRole('alert')).toHaveTextContent('Цей запуск уже закрито.');
        expect(screen.getByText('Наклейка № 6232 вийшла цілою?')).toBeInTheDocument();
    });
});

describe('the phone’s «Передрукувати» from the server («ДР-6»)', () => {
    const NBSP = ' ';
    const answer = {
        open: {
            runs: [
                {
                    run_id: 70,
                    // 09:41 in Kyiv on 28.11.
                    printed_at: '2026-11-28T07:41:00Z',
                    product: 'PRO-TEST-7',
                    order_id: null,
                    paper: 2,
                    open: 1,
                    serials: ['0000000421'],
                },
            ],
            shown: 1,
            total: 1,
            limit: 200,
        },
        scanned: 1,
        history: null,
    };

    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(productionApi.getMyTableBatteries).mockResolvedValue(PACKS);
        vi.mocked(authApi.getMyProduction).mockResolvedValue(day());
        vi.mocked(productionApi.getMyTableRun).mockResolvedValue(null);
    });

    it('draws the table’s paper with nothing printed on this phone, and reprints a row', async () => {
        vi.mocked(productionApi.getMyTableLabels).mockResolvedValue(answer);
        vi.mocked(productionApi.reprintMyTableUnit).mockResolvedValue({
            serial: '0000000421',
            run_id: 80,
            printer_label: 'Принтер столу «Складання 1»',
            printed: ['0000000421'],
            unprinted: [],
            detail: null,
        });
        renderTab();

        expect(
            await screen.findByRole('heading', {
                name: '28.11 о 09:41 · PRO-TEST-7 · без замовлення · не відскановано 1 із 2',
            }),
        ).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: `Передрукувати №${NBSP}421` }));

        await waitFor(() =>
            expect(productionApi.reprintMyTableUnit).toHaveBeenCalledWith('0000000421'),
        );
        expect(
            await screen.findByText('Надіслано ще раз: Принтер столу «Складання 1»'),
        ).toBeInTheDocument();
        expect(productionApi.getMyTableLabels).toHaveBeenCalledWith(0);
    });

    it('marks a label nobody said came out, and its row reprints it with one press', async () => {
        const run = answer.open.runs[0]!;
        vi.mocked(productionApi.getMyTableLabels).mockResolvedValue({
            ...answer,
            open: {
                ...answer.open,
                runs: [
                    {
                        ...run,
                        open: 2,
                        serials: ['0000000421', '0000000439'],
                        uncertain: ['0000000439'],
                    },
                ],
                shown: 2,
                total: 2,
            },
        });
        vi.mocked(productionApi.reprintMyTableUnit).mockResolvedValue({
            serial: '0000000439',
            run_id: 81,
            printer_label: 'Принтер столу «Складання 1»',
            printed: ['0000000439'],
            unprinted: [],
            detail: null,
        });
        renderTab();

        expect(await screen.findByText('Невідомо, чи вийшла')).toBeInTheDocument();
        expect(screen.getAllByText('Невідомо, чи вийшла')).toHaveLength(1);
        await userEvent.click(screen.getByRole('button', { name: `Передрукувати №${NBSP}439` }));

        await waitFor(() =>
            expect(productionApi.reprintMyTableUnit).toHaveBeenCalledWith('0000000439'),
        );
    });

    it('searches by three digits through the phone’s own route', async () => {
        vi.mocked(productionApi.getMyTableLabels).mockResolvedValue(answer);
        vi.mocked(productionApi.searchMyTableLabels).mockResolvedValue({ digits: '999', rows: [] });
        renderTab();

        await userEvent.type(await screen.findByLabelText('Номер наклейки'), '999');

        await waitFor(() => expect(productionApi.searchMyTableLabels).toHaveBeenCalledWith('999'));
        expect(await screen.findByText('Наклейок із цифрами 999 немає.')).toBeInTheDocument();
    });
});
