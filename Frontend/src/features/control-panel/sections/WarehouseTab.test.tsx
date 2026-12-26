import { onlineManager, QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import WarehouseTab from './WarehouseTab';
import { NetworkError, NOT_SENT_OFFLINE } from '@/api/client';
import {
    directorApi,
    type Material,
    type Warehouse,
    type WarehouseMove,
    type WarehousePerson,
} from '@/api/director.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { enterDay } from '@/test/dateField';

vi.mock('@/api/director.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/director.api')>();
    return {
        ...actual,
        directorApi: {
            ...actual.directorApi,
            addTransaction: vi.fn(),
            addTransfer: vi.fn(),
            getArrivalOrders: vi.fn(),
            getWarehouses: vi.fn(),
            getWarehousePeople: vi.fn(),
            getWarehouseMoves: vi.fn(),
            downloadWarehouse: vi.fn(),
            createWarehouse: vi.fn(),
            getMaterialKinds: vi.fn().mockResolvedValue([]),
            // «У-7»'s card sits on the fourth tab; its two reads answer «off, nothing yet».
            getWarehouseSettings: vi.fn().mockResolvedValue({ auto_spend_by_scan: false }),
            getScanWriteOffs: vi.fn().mockResolvedValue([]),
        },
    };
});

// The material editor pulls in the media panel and the kinds dictionary, and
// neither says anything about how stock moves.
vi.mock('@/TabletApp/components/modals/WarehouseMaterialModal', () => ({ default: () => null }));

function place(overrides: Partial<Warehouse> = {}): Warehouse {
    return {
        id: 1,
        name: 'Склад 1',
        is_default: true,
        is_active: true,
        keeper_worker_id: null,
        keeper_name: null,
        created_at: null,
        ...overrides,
    };
}

const MAIN = place();
const SECOND = place({ id: 2, name: 'Склад 2', is_default: false });
const RETIRED = place({ id: 3, name: 'Старий склад', is_default: false, is_active: false });

const NICKEL: Material = {
    id: 3,
    name: 'Нікелева стрічка 0,2×10',
    current_stock: 120.5,
    unit: 'м',
    kind: null,
    stocks: [
        { warehouse_id: 1, quantity: 100 },
        { warehouse_id: 2, quantity: 20.5 },
    ],
};

function move(overrides: Partial<WarehouseMove> = {}): WarehouseMove {
    return {
        id: 1,
        at: '2026-10-23T09:15:00+03:00',
        tx_type: 'OUT',
        type_label: 'Видача',
        material: { id: 3, name: NICKEL.name, unit: 'м' },
        amount: -4,
        warehouse: { id: 1, name: 'Склад 1' },
        transfer: null,
        actor: { id: 7, name: 'Комірник Олена' },
        counterparty: { id: 9, name: 'Бойко Петро' },
        comment: null,
        order_id: null,
        unit_serial: null,
        ...overrides,
    };
}

function renderTab(warehouses: Warehouse[] = [MAIN, SECOND, RETIRED]) {
    vi.mocked(directorApi.getWarehouses).mockResolvedValue(warehouses);
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <MemoryRouter>
            <QueryClientProvider client={queryClient}>
                <ToastProvider>
                    <ConfirmProvider>{children}</ConfirmProvider>
                </ToastProvider>
            </QueryClientProvider>
        </MemoryRouter>
    );
    return render(
        <WarehouseTab
            materials={[NICKEL]}
            specs={[]}
            loadData={vi.fn()}
            permissions={['manage_warehouse', 'view_warehouse']}
        />,
        { wrapper },
    );
}

/** Waits for the warehouses, then presses one of the row's four movements. */
async function press(name: string) {
    const button = await screen.findByRole('button', { name });
    await waitFor(() => expect(button).toBeEnabled());
    await userEvent.click(button);
    return screen.findByRole('dialog');
}

beforeEach(() => {
    vi.clearAllMocks();
    // The open tab is remembered per browser; every test starts on «Залишки».
    window.localStorage.clear();
    vi.mocked(directorApi.getWarehousePeople).mockResolvedValue([]);
    vi.mocked(directorApi.addTransaction).mockResolvedValue({});
    vi.mocked(directorApi.addTransfer).mockResolvedValue({});
    vi.mocked(directorApi.getArrivalOrders).mockResolvedValue([]);
});

describe('«Залишки» — a column per warehouse', () => {
    it('draws each switched-on warehouse as a column and the total last', async () => {
        renderTab();

        const table = await screen.findByRole('table');
        await within(table).findByRole('columnheader', { name: 'Склад 2' });
        const headers = within(table)
            .getAllByRole('columnheader')
            .map((th) => th.textContent);
        expect(headers).toEqual([
            'Фото',
            'Матеріал',
            'Вид',
            'Од.',
            'Склад 1',
            'Склад 2',
            'Разом',
            'Дії',
        ]);
        expect(headers).not.toContain('Старий склад');

        const row = within(table).getByRole('row', { name: new RegExp(NICKEL.name) });
        // Four decimal places and the uk-UA comma, never toFixed(1).
        expect(
            within(row)
                .getAllByRole('cell')
                .map((td) => td.textContent),
        ).toEqual(expect.arrayContaining(['100', '20,5', '120,5']));
    });

    it('greys «Перемістити» and says why while there is one warehouse', async () => {
        renderTab([MAIN]);

        expect(
            await screen.findByText(/«Перемістити» запрацює, коли буде другий склад/),
        ).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Перемістити' })).toBeDisabled();
    });
});

describe('«Видати» and «Повернення» — who took it, who brought it back', () => {
    const PEOPLE: WarehousePerson[] = [
        { id: 5, full_name: 'Яковенко Ірина', spec_order: 2 },
        { id: 2, full_name: 'Іваненко Олег', spec_order: 2 },
        { id: 9, full_name: 'Бойко Петро', spec_order: 1 },
    ];

    it('offers the people in «посада → прізвище» order and records who took it', async () => {
        vi.mocked(directorApi.getWarehousePeople).mockResolvedValue(PEOPLE);
        const user = userEvent.setup();
        renderTab();

        const dialog = await press('Видати');
        const select = await within(dialog).findByLabelText(/Кому видаємо/);
        await waitFor(() => expect(select.querySelectorAll('option')).toHaveLength(4));
        expect(Array.from(select.querySelectorAll('option')).map((o) => o.textContent)).toEqual([
            'Не вказано',
            'Бойко Петро',
            'Іваненко Олег',
            'Яковенко Ірина',
        ]);
        await user.selectOptions(within(dialog).getByLabelText('Склад'), '2');
        await user.selectOptions(select, '2');
        await user.type(within(dialog).getByLabelText(/Кількість/), '4,5');
        await user.click(within(dialog).getByRole('button', { name: 'Підтвердити' }));

        await waitFor(() =>
            expect(directorApi.addTransaction).toHaveBeenCalledWith({
                materialId: 3,
                amount: 4.5,
                type: 'OUT',
                warehouseId: 2,
                comment: 'Ручна видача',
                counterpartyId: 2,
                orderId: undefined,
            }),
        );
    });

    it('a return waits for the person, and says so', async () => {
        vi.mocked(directorApi.getWarehousePeople).mockResolvedValue(PEOPLE);
        const user = userEvent.setup();
        renderTab();

        const dialog = await press('Повернення');
        await user.type(within(dialog).getByLabelText(/Кількість/), '2');
        const confirm = within(dialog).getByRole('button', { name: 'Підтвердити' });
        expect(confirm).toBeDisabled();
        expect(within(dialog).getByText('Оберіть, хто повертає')).toBeInTheDocument();

        const who = within(dialog).getByLabelText('Хто повертає');
        await waitFor(() => expect(who.querySelectorAll('option')).toHaveLength(4));
        await user.selectOptions(who, '9');
        await user.click(confirm);

        await waitFor(() =>
            expect(directorApi.addTransaction).toHaveBeenCalledWith(
                expect.objectContaining({ type: 'RETURN', counterpartyId: 9, warehouseId: 1 }),
            ),
        );
    });

    it('a return says why nobody can be picked when the list of people failed', async () => {
        vi.mocked(directorApi.getWarehousePeople).mockRejectedValue(
            new Error("Немає зв'язку із сервером."),
        );
        const user = userEvent.setup();
        renderTab();

        const dialog = await press('Повернення');
        await user.type(within(dialog).getByLabelText(/Кількість/), '2');

        expect(
            await within(dialog).findByText(
                "Список людей не завантажився (Немає зв'язку із сервером) - закрийте вікно й відкрийте знову",
            ),
        ).toBeInTheDocument();
        expect(within(dialog).queryByText('Оберіть, хто повертає')).not.toBeInTheDocument();
        expect(within(dialog).getByRole('button', { name: 'Підтвердити' })).toBeDisabled();
    });

    it('a refused movement keeps the form open with the server sentence', async () => {
        vi.mocked(directorApi.addTransaction).mockRejectedValue(
            new Error('Недостатньо на «Склад 1»: залишок 100 м, потрібно 500'),
        );
        const user = userEvent.setup();
        renderTab();

        const dialog = await press('Видати');
        await user.type(within(dialog).getByLabelText(/Кількість/), '500');
        await user.click(within(dialog).getByRole('button', { name: 'Підтвердити' }));

        expect(
            await screen.findByText('Недостатньо на «Склад 1»: залишок 100 м, потрібно 500'),
        ).toBeInTheDocument();
        expect(screen.getByRole('dialog')).toBeInTheDocument();
    });
});

/**
 * «АУ-1»: a movement pressed while the device is offline. It used to wait in
 * the page and go out by itself when the link came back, after the storekeeper
 * had written it a second time or given the strip to somebody else.
 */
describe('a movement pressed offline', () => {
    const backOnline = () =>
        act(async () => {
            onlineManager.setOnline(true);
            await Promise.resolve();
        });

    beforeEach(() => {
        const down = new NetworkError(NOT_SENT_OFFLINE);
        vi.mocked(directorApi.addTransaction).mockRejectedValue(down);
        vi.mocked(directorApi.addTransfer).mockRejectedValue(down);
    });
    afterEach(() => onlineManager.setOnline(true));

    it('an issue is refused now, keeps its form, and never goes out by itself', async () => {
        const user = userEvent.setup();
        renderTab();
        const dialog = await press('Видати');
        await user.type(within(dialog).getByLabelText(/Кількість/), '4');
        onlineManager.setOnline(false);

        await user.click(within(dialog).getByRole('button', { name: 'Підтвердити' }));

        expect(await screen.findByText(NOT_SENT_OFFLINE)).toBeInTheDocument();
        await backOnline();
        expect(directorApi.addTransaction).toHaveBeenCalledTimes(1);
        expect(within(screen.getByRole('dialog')).getByLabelText(/Кількість/)).toHaveValue('4');
    });

    it('so is a move between two warehouses', async () => {
        const user = userEvent.setup();
        renderTab();
        const dialog = await press('Перемістити');
        await user.type(within(dialog).getByLabelText(/Кількість/), '4');
        onlineManager.setOnline(false);

        await user.click(within(dialog).getByRole('button', { name: 'Перемістити' }));

        expect(await screen.findByText(NOT_SENT_OFFLINE)).toBeInTheDocument();
        await backOnline();
        expect(directorApi.addTransfer).toHaveBeenCalledTimes(1);
        expect(screen.getByRole('dialog')).toBeInTheDocument();
    });
});

/**
 * «До замовлення» on a receipt («У-6», 02.10.2026): the orders short of this
 * very material first, with how much; the pick rides the receipt as its
 * `order_id`; an issue never offers it.
 */
describe('«Прихід» to an order', () => {
    beforeEach(() => {
        vi.mocked(directorApi.getArrivalOrders).mockResolvedValue([
            { id: 11, customer: 'ТОВ «Дніпро-Енерго»', due_date: '2026-10-10', short: {} },
            {
                id: 12,
                customer: 'ТОВ «Дніпро-Енерго»',
                due_date: '2026-10-20',
                short: { '3': 44.4 },
            },
        ]);
    });

    it('lists the short order first and books the receipt to the one picked', async () => {
        const user = userEvent.setup();
        renderTab();

        const dialog = await press('Прихід');
        const select = await within(dialog).findByLabelText(/До замовлення/);
        expect(Array.from(select.querySelectorAll('option')).map((o) => o.textContent)).toEqual([
            'Без замовлення',
            '№ 12 · ТОВ «Дніпро-Енерго» - не вистачає 44,4 м',
            '№ 11 · ТОВ «Дніпро-Енерго»',
        ]);
        await user.selectOptions(select, '12');
        await user.type(within(dialog).getByLabelText(/Кількість/), '50');
        await user.click(within(dialog).getByRole('button', { name: 'Підтвердити' }));

        await waitFor(() =>
            expect(directorApi.addTransaction).toHaveBeenCalledWith({
                materialId: 3,
                amount: 50,
                type: 'IN',
                warehouseId: 1,
                comment: 'Прихід від постачальника',
                counterpartyId: undefined,
                orderId: 12,
            }),
        );
    });

    it('an issue offers no order and sends none', async () => {
        renderTab();
        const dialog = await press('Видати');
        await within(dialog).findByLabelText(/Кому видаємо/);
        expect(within(dialog).queryByLabelText(/До замовлення/)).not.toBeInTheDocument();
        expect(directorApi.getArrivalOrders).not.toHaveBeenCalled();
    });
});

describe('«Перемістити» — four fields', () => {
    it('opens on the row with from, to, material and amount, and moves both shelves', async () => {
        const user = userEvent.setup();
        renderTab();

        const dialog = await press('Перемістити');
        const from = within(dialog).getByLabelText('Звідки');
        const to = within(dialog).getByLabelText('Куди');
        const material = within(dialog).getByLabelText('Матеріал');
        const quantity = within(dialog).getByLabelText(/Кількість/);
        expect(within(dialog).getAllByRole('combobox')).toHaveLength(3);
        expect(within(dialog).getAllByRole('textbox')).toEqual([quantity]);
        expect([from, to, material].map((s) => (s as HTMLSelectElement).value)).toEqual([
            '1',
            '2',
            '3',
        ]);
        // A switched-off warehouse is no destination.
        expect(Array.from(to.querySelectorAll('option')).map((o) => o.textContent)).toEqual([
            'Склад 1',
            'Склад 2',
        ]);
        expect(within(dialog).getByText('Там зараз 100 м')).toBeInTheDocument();

        await user.selectOptions(to, '1');
        expect(
            within(dialog).getByText('Склад «звідки» і склад «куди» мають бути різними'),
        ).toBeInTheDocument();
        await user.selectOptions(to, '2');
        await user.type(quantity, '7,25');
        await user.click(within(dialog).getByRole('button', { name: 'Перемістити' }));

        await waitFor(() =>
            expect(directorApi.addTransfer).toHaveBeenCalledWith({
                materialId: 3,
                fromWarehouseId: 1,
                toWarehouseId: 2,
                amount: 7.25,
            }),
        );
        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    });
});

describe('«Рухи» — the filters and the file', () => {
    beforeEach(() => {
        vi.mocked(directorApi.getWarehouseMoves).mockResolvedValue({
            dateFrom: '2026-10-10',
            dateTo: '2026-10-23',
            total: 3,
            rows: [
                move(),
                move({
                    id: 2,
                    tx_type: 'TRANSFER',
                    type_label: 'Переміщення',
                    amount: 5,
                    warehouse: { id: 2, name: 'Склад 2' },
                    transfer: { from: { id: 1, name: 'Склад 1' }, to: { id: 2, name: 'Склад 2' } },
                    counterparty: null,
                }),
            ],
        });
    });

    async function openMoves() {
        renderTab();
        await userEvent.click(await screen.findByRole('tab', { name: /Рухи/ }));
    }

    it('reads two weeks by default, says «показано N з M», and re-reads on each filter', async () => {
        const user = userEvent.setup();
        await openMoves();

        expect(
            await screen.findByText('Показано 2 з 3 за 10.10.2026 - 23.10.2026', { exact: false }),
        ).toBeInTheDocument();
        expect(directorApi.getWarehouseMoves).toHaveBeenLastCalledWith({
            warehouseId: null,
            materialId: null,
            txType: null,
            dateFrom: '',
            dateTo: '',
        });
        expect(screen.getByText('Склад 1 → Склад 2')).toBeInTheDocument();
        expect(screen.getByText('−4 м')).toBeInTheDocument();
        expect(screen.getByText('+5 м')).toBeInTheDocument();

        // A switched-off warehouse's history stays readable.
        const where = screen.getByRole('combobox', { name: 'Склад' });
        expect(Array.from(where.querySelectorAll('option')).map((o) => o.textContent)).toContain(
            'Старий склад (вимкнено)',
        );
        await user.selectOptions(where, '2');
        await user.selectOptions(screen.getByRole('combobox', { name: 'Тип' }), 'TRANSFER');
        await user.selectOptions(screen.getByRole('combobox', { name: 'Матеріал' }), '3');

        await waitFor(() =>
            expect(directorApi.getWarehouseMoves).toHaveBeenLastCalledWith({
                warehouseId: 2,
                materialId: 3,
                txType: 'TRANSFER',
                dateFrom: '',
                dateTo: '',
            }),
        );
    });

    it('greys «Excel за період» with its reason until both days are set', async () => {
        await openMoves();

        const excel = await screen.findByRole('button', { name: /Excel за період/ });
        expect(excel).toBeDisabled();
        expect(screen.getByText('Оберіть період')).toBeInTheDocument();

        enterDay(screen.getByLabelText('Період від'), '2026-10-01');
        expect(excel).toBeDisabled();
        enterDay(screen.getByLabelText('Період до'), '2026-10-20');
        expect(excel).toBeEnabled();
        expect(screen.queryByText('Оберіть період')).not.toBeInTheDocument();
    });

    it('says a refused file under the button', async () => {
        vi.mocked(directorApi.downloadWarehouse).mockRejectedValue(
            new Error('Період не більше 92 днів'),
        );
        await openMoves();

        enterDay(await screen.findByLabelText('Період від'), '2026-01-01');
        enterDay(screen.getByLabelText('Період до'), '2026-10-20');
        await userEvent.click(screen.getByRole('button', { name: /Excel за період/ }));

        expect(await screen.findByRole('alert')).toHaveTextContent('Період не більше 92 днів');
        expect(directorApi.downloadWarehouse).toHaveBeenCalledWith(
            '2026-01-01',
            '2026-10-20',
            null,
        );
    });
});

describe('«Склади»', () => {
    it('lists them with no delete and refuses a nameless one on the spot', async () => {
        const user = userEvent.setup();
        renderTab();
        await user.click(await screen.findByRole('tab', { name: /Склади/ }));

        const table = await screen.findByRole('table');
        expect(within(table).getByText('Основний')).toBeInTheDocument();
        expect(within(table).getByText('Вимкнено')).toBeInTheDocument();
        expect(within(table).queryByRole('button', { name: /Видалити/ })).not.toBeInTheDocument();
        expect(within(table).getAllByRole('button', { name: 'Зробити основним' })).toHaveLength(1);

        await user.click(screen.getByRole('button', { name: 'Додати склад' }));
        expect(screen.getByText('Вкажіть назву складу')).toBeInTheDocument();
        expect(directorApi.createWarehouse).not.toHaveBeenCalled();
    });
});
