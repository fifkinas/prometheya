import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import ShipmentsTab from './ShipmentsTab';
import { ApiError } from '@/api/client';
import { ordersApi, type OrderFile } from '@/api/orders.api';
import { shipmentsApi, type RegisterTruck, type ShipmentRegister } from '@/api/shipments.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { daysBeforeISO, formatFullDate, todayKyivISO } from '@/lib/date';
import { orderDetail, orderItem } from '@/test/orders';

/**
 * «Відвантаження» («ЗВ-10», «ЗВ-11»).
 *
 * What is pinned: the search, the period and the paper reach the server; the
 * days it chose itself are said; a cancelled truck stays crossed out with its
 * reason and outside the sum; the waybill is added in the row, its number, its
 * files or both, each file with its own state («ЗВ-16»); and a truck is
 * corrected as it should have been, with the cap, the reason and the server's
 * refusal where the person looks.
 */

vi.mock('@/api/orders.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/orders.api')>();
    return {
        ...actual,
        ordersApi: {
            get: vi.fn(),
            articles: vi.fn(),
            setWaybill: vi.fn(),
            attachWaybill: vi.fn(),
            downloadWaybill: vi.fn(),
            list: vi.fn(),
        },
    };
});
vi.mock('@/api/shipments.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/shipments.api')>();
    return { ...actual, shipmentsApi: { register: vi.fn(), correct: vi.fn() } };
});
vi.mock('@/hooks/useDashboardChannel', () => ({ useDashboardChannel: vi.fn() }));
vi.mock('@/hooks/useStationChannel', () => ({ useStationChannel: vi.fn() }));

const EVE = 'PRO-3S4P-21700-EVE50PL-01';
const line = (shipment_id: number, quantity: number) => ({
    shipment_id,
    item_id: 1,
    battery_id: 3,
    article: EVE,
    quantity,
});

const truck = (over: Partial<RegisterTruck> = {}): RegisterTruck => ({
    id: 52,
    number: 2,
    sent_at: '2026-12-14T13:55:00+02:00',
    sent_by_name: 'Мельник Олег',
    note: null,
    waybill_number: null,
    scans: 0,
    rows: [line(102, 1920)],
    voided_rows: [],
    total: 1920,
    voided: false,
    order: {
        id: 4,
        order_number: 'ORD-00004',
        customer: 'ВІМСАП',
        external_number: null,
        status: 'placed',
    },
    ...over,
});
const cancelled = truck({
    id: 51,
    number: 1,
    sent_at: '2026-12-14T13:52:00+02:00',
    rows: [],
    voided_rows: [
        {
            ...line(101, 1920),
            voided_at: '2026-12-14T13:54:00+02:00',
            voided_by_name: 'Мельник Олег',
            void_reason: 'невірні дані',
        },
    ],
    total: 0,
    voided: true,
});
const page = (over: Partial<ShipmentRegister> = {}): ShipmentRegister => ({
    trucks: [truck(), cancelled],
    summary: { trucks: 1, pieces: 1920, without_waybill: 1 },
    next_cursor: null,
    period_default: false,
    date_from: null,
    date_to: null,
    ...over,
});

/** The order the truck left on, as its own page answers it. */
const order = (over: Parameters<typeof orderDetail>[0] = {}) =>
    orderDetail({
        id: 4,
        customer: 'ВІМСАП',
        total: 2810,
        shipped: 1920,
        remaining: 890,
        items: [
            orderItem({
                item_id: 1,
                battery_id: 3,
                article: EVE,
                quantity: 2010,
                shipped: 1920,
                remaining: 90,
                on_shelf: 0,
                sendable: 0,
            }),
            orderItem({
                item_id: 2,
                battery_id: 5,
                article: 'PRO-6S3P-21700-50S-01',
                quantity: 800,
                shipped: 0,
                remaining: 800,
                on_shelf: 300,
                sendable: 300,
            }),
        ],
        trucks: [
            {
                id: 52,
                number: 2,
                sent_at: '2026-12-14T13:55:00+02:00',
                sent_by_name: 'Мельник Олег',
                note: null,
                waybill_number: null,
                waybill_by_name: null,
                waybill_at: null,
                voided: false,
                rows: [
                    {
                        id: 102,
                        item_id: 1,
                        article: EVE,
                        quantity: 1920,
                        shipped_at: '2026-12-14T13:55:00+02:00',
                        shipped_by_name: 'Мельник Олег',
                        note: null,
                        voided_at: null,
                        voided_by_name: null,
                        void_reason: null,
                    },
                ],
                files: [],
            },
        ],
        acts: {
            may_edit: false,
            may_cancel: false,
            may_ship: false,
            ship_refusal: null,
            may_void: true,
        },
        ...over,
    });

function renderTab() {
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    render(
        <QueryClientProvider client={client}>
            <ToastProvider>
                <ConfirmProvider>
                    <ShipmentsTab live={false} />
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>,
    );
}
const asked = () => vi.mocked(shipmentsApi.register).mock.calls.at(-1)?.[0];
/** What the server answers for a scan it kept. */
const SCAN: OrderFile = {
    id: 7,
    kind: 'waybill',
    truck_id: 52,
    filename: 'ttn.pdf',
    content_type: 'application/pdf',
    size_bytes: 1200,
    uploaded_by_name: 'Мельник Олег',
    uploaded_at: '2026-12-14T14:00:00+02:00',
};
const openEdit = async () => {
    await userEvent.click(
        await screen.findByRole('button', { name: 'Змінити відправку № 2 замовлення № 4' }),
    );
    const dialog = await screen.findByRole('dialog', { name: 'Змінити відправку № 2' });
    await within(dialog).findByLabelText(`Стане: ${EVE}`);
    return dialog;
};

describe('«Відвантаження» («ЗВ-10»)', () => {
    beforeEach(() => {
        vi.mocked(shipmentsApi.register).mockReset().mockResolvedValue(page());
        vi.mocked(shipmentsApi.correct).mockReset();
        vi.mocked(ordersApi.articles).mockResolvedValue([]);
        vi.mocked(ordersApi.get).mockReset().mockResolvedValue(order());
        vi.mocked(ordersApi.setWaybill).mockReset();
        vi.mocked(ordersApi.attachWaybill).mockReset();
        vi.mocked(ordersApi.downloadWaybill).mockReset();
    });

    it('draws the trucks, the sum without the cancelled one, and its reason', async () => {
        renderTab();
        const rows = await screen.findAllByRole('row');
        expect(rows).toHaveLength(3);
        expect(rows[1]).toHaveTextContent('14.12.2026 13:55');
        expect(rows[1]).toHaveTextContent('не додано');
        expect(rows[2]).toHaveTextContent('скасовано о 13:54, Мельник Олег: невірні дані');
        expect(within(rows[2]!).queryByRole('button', { name: /Змінити/ })).toBeNull();
        expect(screen.getByText(/^Відправок/)).toHaveTextContent(
            'Відправок 1 · виробів 1 920 · без ТТН 1',
        );
        expect(screen.getByText('Скасовані відправки у підсумок не входять.')).toBeVisible();
    });

    it('asks no period at first and says which days the server chose', async () => {
        const from = daysBeforeISO(todayKyivISO(), 89);
        vi.mocked(shipmentsApi.register).mockResolvedValue(
            page({ period_default: true, date_from: from }),
        );
        renderTab();
        expect(
            await screen.findByText(
                `Показано відправки за 90 днів, від ${formatFullDate(from)}. Давніші знайде пошук або «Свій період».`,
            ),
        ).toBeVisible();
        expect(asked()).toEqual({ waybill: 'any' });
        // No chip says «Весь час» over a list of 90 days (17.12.2026).
        const period = screen.getByRole('group', { name: 'Період' });
        for (const chip of within(period).getAllByRole('button')) {
            expect(chip).toHaveAttribute('aria-pressed', 'false');
        }
    });

    it('«Весь час» asks for every truck there was, not the last days', async () => {
        renderTab();
        await screen.findAllByRole('row');
        await userEvent.click(screen.getByRole('button', { name: 'Весь час' }));
        await waitFor(() => expect(asked()).toEqual({ date_from: '2000-01-01', waybill: 'any' }));
        expect(screen.getByRole('button', { name: 'Весь час' })).toHaveAttribute(
            'aria-pressed',
            'true',
        );
    });

    it('sends the words, the day and the paper, and the next page by its cursor', async () => {
        vi.mocked(shipmentsApi.register).mockResolvedValue(page({ next_cursor: 'c1' }));
        renderTab();
        await screen.findAllByRole('row');
        await userEvent.click(screen.getByRole('button', { name: 'Показати ще' }));
        await waitFor(() =>
            expect(vi.mocked(shipmentsApi.register).mock.calls.at(-1)?.[1].cursor).toBe('c1'),
        );
        await userEvent.click(screen.getByRole('button', { name: 'Сьогодні' }));
        await userEvent.click(screen.getByRole('button', { name: 'Без ТТН' }));
        await userEvent.type(screen.getByLabelText('Пошук відправок'), 'ВІМСАП 4');
        const today = todayKyivISO();
        await waitFor(() =>
            expect(asked()).toEqual({
                q: 'ВІМСАП 4',
                date_from: today,
                date_to: today,
                waybill: 'without',
            }),
        );
    });

    it('adds the waybill number in the row, and keeps it typed when the server refuses', async () => {
        const REFUSED = 'ТТН 59000 вже записано у відправці № 1 замовлення № 3';
        vi.mocked(ordersApi.setWaybill).mockRejectedValueOnce(
            new ApiError(409, { detail: REFUSED }),
        );
        renderTab();
        await userEvent.click(await screen.findByRole('button', { name: 'Додати ТТН' }));
        const field = screen.getByLabelText('Номер ТТН, відправка № 2 замовлення № 4');
        expect(
            screen.getByText('PDF або фото, до 10 МБ кожен. Можна номер, файл або обидва.'),
        ).toBeVisible();
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));
        expect(screen.getByRole('alert')).toHaveTextContent('Впишіть номер ТТН або додайте файл.');
        expect(ordersApi.setWaybill).not.toHaveBeenCalled();
        await userEvent.type(field, '59000{Enter}');
        expect(await screen.findByText(REFUSED)).toBeVisible();
        expect(field).toHaveValue('59000');
        vi.mocked(ordersApi.setWaybill).mockResolvedValueOnce(order());
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));
        expect(await screen.findByText('ТТН додано до відправки № 2')).toBeVisible();
        expect(ordersApi.setWaybill).toHaveBeenLastCalledWith(4, 52, '59000');
        expect(ordersApi.attachWaybill).not.toHaveBeenCalled();
        expect(field).not.toBeInTheDocument();
    });

    it('takes a file alone, without a number', async () => {
        const scan = new File(['%PDF-1.4'], 'ttn.pdf', { type: 'application/pdf' });
        vi.mocked(ordersApi.attachWaybill).mockResolvedValueOnce(SCAN);
        renderTab();
        await userEvent.click(await screen.findByRole('button', { name: 'Додати ТТН' }));
        await userEvent.upload(screen.getByLabelText('Файли ТТН відправки № 2'), scan);
        const lines = await screen.findByRole('list', { name: 'Файли ТТН' });
        expect(within(lines).getByRole('listitem')).toHaveTextContent(/ttn\.pdf.*, PDF.*Прийнято/);
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));
        expect(await screen.findByText('ТТН додано до відправки № 2')).toBeVisible();
        expect(ordersApi.attachWaybill).toHaveBeenCalledWith(4, 52, scan);
        expect(ordersApi.setWaybill).not.toHaveBeenCalled();
    });

    it('sends the number and the files, and one refused file never hides the others', async () => {
        const good = new File(['%PDF-1.4'], 'ttn-1.pdf', { type: 'application/pdf' });
        const odd = new File(['%PDF-1.4'], 'ttn-2.pdf', { type: 'application/pdf' });
        const big = new File(['%PDF-1.4'], 'skan-ttn.pdf', { type: 'application/pdf' });
        Object.defineProperty(big, 'size', { value: 10 * 1024 * 1024 + 1 });
        const NOT_A_PDF = 'Файл ттн-2.pdf не схожий на PDF чи фото';
        vi.mocked(ordersApi.setWaybill).mockResolvedValueOnce(order());
        vi.mocked(ordersApi.attachWaybill).mockImplementation((_id, _truck, file) =>
            file === odd
                ? Promise.reject(new ApiError(422, { detail: NOT_A_PDF }))
                : Promise.resolve(SCAN),
        );
        renderTab();
        await userEvent.click(await screen.findByRole('button', { name: 'Додати ТТН' }));
        await userEvent.type(
            screen.getByLabelText('Номер ТТН, відправка № 2 замовлення № 4'),
            '20450123456789',
        );
        await userEvent.upload(screen.getByLabelText('Файли ТТН відправки № 2'), [good, odd, big]);
        const lines = await screen.findByRole('list', { name: 'Файли ТТН' });
        const [first, second, third] = within(lines).getAllByRole('listitem');
        expect(third).toHaveTextContent('Не прийнято');
        expect(third).toHaveTextContent(
            'Файл більший за 10 МБ. Зменшіть його або сфотографуйте ТТН.',
        );

        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));
        await waitFor(() => expect(second).toHaveTextContent(NOT_A_PDF));
        expect(ordersApi.setWaybill).toHaveBeenCalledWith(4, 52, '20450123456789');
        // Files compare equal by value; which ones went is asked by identity.
        const sent = vi.mocked(ordersApi.attachWaybill).mock.calls.map((call) => call[2]);
        expect(sent).toHaveLength(2);
        expect(sent[0]).toBe(good);
        expect(sent[1]).toBe(odd);
        expect(first).toHaveTextContent('Збережено');
        expect(second).toHaveTextContent('Не прийнято');
        expect(third).toHaveTextContent('Не прийнято');
        // Not everything reached the server: the form stays and says so line by line.
        expect(screen.getByText('Номер збережено.')).toBeVisible();
        expect(screen.queryByText('ТТН додано до відправки № 2')).toBeNull();
    });

    it('a row with scans shows the clip with their count, and a press opens each', async () => {
        vi.mocked(shipmentsApi.register).mockResolvedValue(
            page({
                trucks: [
                    truck({
                        waybill_number: '20450123456789',
                        scans: 2,
                        scan_files: [
                            { id: 7, filename: 'ttn-1.pdf', size_bytes: 1200 },
                            { id: 8, filename: 'IMG_4127.jpg', size_bytes: 900 },
                        ],
                    }),
                ],
            }),
        );
        renderTab();
        await userEvent.click(
            await screen.findByRole('button', { name: 'Файли ТТН відправки № 2: 2 файли' }),
        );
        await userEvent.click(screen.getByRole('button', { name: 'IMG_4127.jpg' }));
        expect(ordersApi.downloadWaybill).toHaveBeenCalledWith(4, 52, {
            id: 8,
            filename: 'IMG_4127.jpg',
            size_bytes: 900,
        });
        expect(screen.queryByRole('button', { name: 'Додати ТТН' })).toBeNull();
    });

    it('opens the order, and «До списку» comes back to the register', async () => {
        renderTab();
        await userEvent.click((await screen.findAllByRole('button', { name: /№\s4 ВІМСАП/ }))[0]!);
        await screen.findByRole('heading', { name: /№\s4/ });
        await userEvent.click(screen.getByRole('button', { name: 'До списку' }));
        expect(await screen.findByLabelText('Пошук відправок')).toBeVisible();
    });
});

describe('«Змінити відправку» («ЗВ-11»)', () => {
    beforeEach(() => {
        vi.mocked(shipmentsApi.register).mockReset().mockResolvedValue(page());
        vi.mocked(shipmentsApi.correct).mockReset();
        vi.mocked(ordersApi.articles).mockResolvedValue([]);
        vi.mocked(ordersApi.get).mockReset().mockResolvedValue(order());
    });

    it('says the cap and the effect, asks the reason, and keeps the form on a refusal', async () => {
        const REFUSED = 'Час відправки не може бути в майбутньому';
        vi.mocked(shipmentsApi.correct).mockRejectedValueOnce(
            new ApiError(422, { detail: REFUSED }),
        );
        renderTab();
        const dialog = await openEdit();
        expect(dialog).toHaveTextContent('Замовлення № 4, ВІМСАП. Відправлено 14.12.2026 о 13:55');
        expect(dialog).toHaveTextContent('не більше 1 920');
        expect(dialog).toHaveTextContent('у машині 1 920, на полиці ще 0');
        // Nothing changed: nothing to press, and no reason asked.
        expect(within(dialog).getByRole('button', { name: 'Зберегти зміни' })).toBeDisabled();
        expect(within(dialog).queryByLabelText('Причина виправлення')).toBeNull();

        const now = within(dialog).getByLabelText(`Стане: ${EVE}`);
        await userEvent.clear(now);
        await userEvent.type(now, '1900');
        expect(dialog).toHaveTextContent('20 шт повернуться на полицю, залишиться відправити 910.');
        const press = within(dialog).getByRole('button', {
            name: /^Виправити: 1\s900 замість 1\s920$/,
        });
        await userEvent.click(press);
        expect(within(dialog).getByText('Напишіть причину виправлення')).toBeVisible();
        expect(shipmentsApi.correct).not.toHaveBeenCalled();

        await userEvent.type(
            within(dialog).getByLabelText('Причина виправлення'),
            'Перерахували: на 20 менше',
        );
        await userEvent.click(press);
        expect(await within(dialog).findByRole('alert')).toHaveTextContent(REFUSED);
        expect(shipmentsApi.correct).toHaveBeenCalledWith(52, {
            items: [{ battery_id: 3, count: 1900 }],
            reason: 'Перерахували: на 20 менше',
        });

        vi.mocked(shipmentsApi.correct).mockResolvedValueOnce(order());
        await userEvent.click(press);
        expect(await screen.findByText('Відправку № 2 виправлено')).toBeVisible();
        await waitFor(() => expect(dialog).not.toBeInTheDocument());
    });

    it('adds an article of the order the truck did not carry', async () => {
        vi.mocked(shipmentsApi.correct).mockResolvedValue(order());
        renderTab();
        const dialog = await openEdit();
        await userEvent.click(
            within(dialog).getByRole('button', { name: 'Додати PRO-6S3P-21700-50S-01' }),
        );
        expect(dialog).toHaveTextContent('не більше 300');
        await userEvent.click(within(dialog).getByRole('button', { name: 'Зберегти зміни' }));
        expect(within(dialog).getByText('Впишіть кількість')).toBeVisible();
        await userEvent.type(within(dialog).getByLabelText('Стане: PRO-6S3P-21700-50S-01'), '120');
        await userEvent.type(within(dialog).getByLabelText('Причина виправлення'), 'забули');
        await userEvent.click(
            within(dialog).getByRole('button', { name: 'Виправити: 120 замість 0' }),
        );
        await waitFor(() =>
            expect(shipmentsApi.correct).toHaveBeenCalledWith(52, {
                items: [{ battery_id: 5, count: 120 }],
                reason: 'забули',
            }),
        );
    });

    it('a truck emptied to zero is not a correction: it says how to take it off', async () => {
        renderTab();
        const dialog = await openEdit();
        const now = within(dialog).getByLabelText(`Стане: ${EVE}`);
        await userEvent.clear(now);
        await userEvent.type(now, '0');
        expect(dialog).toHaveTextContent(
            'Щоб прибрати відправку цілком, відкрийте замовлення № 4 і натисніть «Скасувати»',
        );
        expect(within(dialog).getByRole('button', { name: /^Виправити/ })).toBeDisabled();
    });

    it('says who may correct a truck to a person who may not', async () => {
        vi.mocked(ordersApi.get).mockResolvedValue(
            order({
                acts: { may_edit: true, may_cancel: true, may_ship: false, ship_refusal: null },
            }),
        );
        renderTab();
        await userEvent.click(
            await screen.findByRole('button', { name: 'Змінити відправку № 2 замовлення № 4' }),
        );
        expect(
            await screen.findByText('Відправку змінює той, хто має право відправляти замовлення.'),
        ).toBeVisible();
        expect(screen.queryByLabelText(`Стане: ${EVE}`)).toBeNull();
    });
});
