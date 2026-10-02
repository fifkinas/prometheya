import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import OrderForm from './OrderForm';
import { ApiError } from '@/api/client';
import { ordersApi } from '@/api/orders.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import { orderArticle, orderDetail, orderItem, stockAnswer, stockLine } from '@/test/orders';

/**
 * «Нове замовлення» / «Виправити» («У-2»).
 *
 * What is pinned: the form sends what was typed and lets the server judge it
 * (a refusal is the server's sentence, in place under the button); a file over
 * 5 MB is refused before anything is sent; a file that fails after the order
 * stands is named to the order page, not lost; and a correction carries its
 * explanation and shows how far below the made count a row may not go.
 *
 * «У-6»: nothing is placed on a stock answer the partner has not seen — the
 * press checks first when no check of these very rows exists, a short answer
 * stops there and turns the button into «Розмістити попри нестачу», and only
 * that second press sends `acknowledge_short`.
 */

vi.mock('@/api/orders.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/orders.api')>();
    return {
        ...actual,
        ordersApi: {
            list: vi.fn(),
            get: vi.fn(),
            articles: vi.fn(),
            checkStock: vi.fn(),
            setShortage: vi.fn(),
            place: vi.fn(),
            correct: vi.fn(),
            cancel: vi.fn(),
            ship: vi.fn(),
            attach: vi.fn(),
            download: vi.fn(),
            removeFile: vi.fn(),
        },
    };
});

function renderForm(props: Partial<Parameters<typeof OrderForm>[0]> = {}) {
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
    const onSaved = vi.fn();
    const onCancel = vi.fn();
    render(<OrderForm onSaved={onSaved} onCancel={onCancel} {...props} />, { wrapper });
    return { onSaved, onCancel };
}

const ARTICLES = [
    orderArticle(),
    orderArticle({ id: 8, name: 'PRO-8S4P-21700-EVE50PL', cell_code: 'EVE50PL' }),
    orderArticle({ id: 9, name: 'Li-ion 3S4P', manufacturer: null, cell_code: null }),
];

describe('OrderForm', () => {
    beforeEach(() => {
        vi.mocked(ordersApi.articles).mockResolvedValue(ARTICLES);
        vi.mocked(ordersApi.place).mockReset();
        vi.mocked(ordersApi.correct).mockReset();
        vi.mocked(ordersApi.attach).mockReset();
        vi.mocked(ordersApi.get).mockReset();
        vi.mocked(ordersApi.checkStock).mockReset();
        vi.mocked(ordersApi.checkStock).mockResolvedValue(stockAnswer());
    });

    it('places what was typed, the customer prefilled from the last order', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.place).mockResolvedValue(orderDetail({ id: 40 }));
        const { onSaved } = renderForm({ lastCustomer: 'ТОВ «Дніпро-Енерго»' });

        expect(screen.getByLabelText('Замовник')).toHaveValue('ТОВ «Дніпро-Енерго»');
        await user.click(
            await screen.findByRole('button', { name: 'Додати PRO-3S4P-21700-EVE50E' }),
        );
        expect(screen.getByText('уже в замовленні')).toBeInTheDocument();
        // «Додати», «Вибрати файл» and «Перевірити склад» sit inside the form:
        // none of them may submit it.
        await user.click(screen.getByRole('button', { name: 'Вибрати файл' }));
        expect(ordersApi.checkStock).not.toHaveBeenCalled();
        expect(ordersApi.place).not.toHaveBeenCalled();
        await user.type(screen.getByLabelText('Кількість, шт'), '1 500');
        await user.type(screen.getByLabelText('Номер замовлення у замовника'), 'DN-881');
        await user.click(screen.getByRole('button', { name: 'Розмістити замовлення' }));

        await waitFor(() => expect(onSaved).toHaveBeenCalledWith(40, []));
        expect(ordersApi.checkStock).toHaveBeenCalledWith([{ battery_id: 7, quantity: 1500 }]);
        expect(ordersApi.place).toHaveBeenCalledWith(
            {
                customer: 'ТОВ «Дніпро-Енерго»',
                external_number: 'DN-881',
                due_date: null,
                note: '',
                items: [{ battery_id: 7, quantity: 1500 }],
            },
            false,
        );
    });

    it('«Перевірити склад» draws the green answer and places without a second question', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.place).mockResolvedValue(orderDetail({ id: 42 }));
        const { onSaved } = renderForm({ lastCustomer: 'ТОВ «Дніпро-Енерго»' });
        await user.click(
            await screen.findByRole('button', { name: 'Додати PRO-3S4P-21700-EVE50E' }),
        );
        await user.type(screen.getByLabelText('Кількість, шт'), '1000');
        await user.click(screen.getByRole('button', { name: 'Перевірити склад' }));

        expect(await screen.findByText('Складу вистачає')).toBeInTheDocument();
        // uk-UA groups thousands with a no-break space.
        expect(screen.getByRole('cell', { name: /^3\s000\sшт$/ })).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Розмістити замовлення' }));

        await waitFor(() => expect(onSaved).toHaveBeenCalledWith(42, []));
        // The fresh answer is reused: the press does not ask the shelf again.
        expect(ordersApi.checkStock).toHaveBeenCalledTimes(1);
        expect(vi.mocked(ordersApi.place).mock.calls[0]?.[1]).toBe(false);
    });

    // «У-2b» (owner, 02.10.2026): «ждёт… там снизу пишет „очікуйте“».
    it.each([
        ['«Перевірити склад»', 'Перевірити склад'],
        ['«Розмістити замовлення», which checks first', 'Розмістити замовлення'],
    ])(
        'says «Очікуйте» while the shelf is asked from %s, and the answer replaces it',
        async (_, button) => {
            const user = userEvent.setup();
            let answer: (value: ReturnType<typeof stockAnswer>) => void = () => {};
            vi.mocked(ordersApi.checkStock).mockReturnValue(
                new Promise((resolve) => {
                    answer = resolve;
                }),
            );
            vi.mocked(ordersApi.place).mockResolvedValue(orderDetail({ id: 44 }));
            renderForm({ lastCustomer: 'ТОВ «Дніпро-Енерго»' });
            await user.click(
                await screen.findByRole('button', { name: 'Додати PRO-3S4P-21700-EVE50E' }),
            );
            await user.type(screen.getByLabelText('Кількість, шт'), '1000');
            await user.click(screen.getByRole('button', { name: button }));

            expect(
                await screen.findByText('Очікуйте — рахуємо комплектуючі й перевіряємо склад…'),
            ).toHaveAttribute('role', 'status');
            answer(stockAnswer());

            expect(await screen.findByText('Складу вистачає')).toBeInTheDocument();
            expect(screen.queryByText(/Очікуйте/)).not.toBeInTheDocument();
        },
    );

    it('a short answer stops the first press; «Розмістити попри нестачу» places', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.checkStock).mockResolvedValue(
            stockAnswer({
                status: 'short',
                lines: [
                    stockLine({ in_stock: 2500, short: 500 }),
                    stockLine({
                        material_id: 4,
                        name: 'Нікелева стрічка',
                        unit: 'м',
                        needed: 450,
                        in_stock: 405.6,
                        short: 44.4,
                    }),
                ],
                short_words: 'Балансувальний провід 500 шт, Нікелева стрічка 44,4 м',
                sentence: 'Не вистачає: Балансувальний провід 500 шт, Нікелева стрічка 44,4 м',
            }),
        );
        vi.mocked(ordersApi.place).mockResolvedValue(orderDetail({ id: 43 }));
        const { onSaved } = renderForm({ lastCustomer: 'ТОВ «Дніпро-Енерго»' });
        await user.click(
            await screen.findByRole('button', { name: 'Додати PRO-3S4P-21700-EVE50E' }),
        );
        await user.type(screen.getByLabelText('Кількість, шт'), '1000');
        await user.click(screen.getByRole('button', { name: 'Розмістити замовлення' }));

        expect(
            await screen.findByText(
                'Не вистачає: Балансувальний провід 500 шт, Нікелева стрічка 44,4 м',
            ),
        ).toBeInTheDocument();
        expect(screen.getByRole('cell', { name: '44,4 м' })).toBeInTheDocument();
        expect(ordersApi.place).not.toHaveBeenCalled();

        await user.click(screen.getByRole('button', { name: 'Розмістити попри нестачу' }));
        await waitFor(() => expect(onSaved).toHaveBeenCalledWith(43, []));
        expect(vi.mocked(ordersApi.place).mock.calls[0]?.[1]).toBe(true);
    });

    it('a changed row makes the answer stale and the button plain again', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.checkStock).mockResolvedValue(
            stockAnswer({
                status: 'short',
                lines: [stockLine({ in_stock: 2500, short: 500 })],
                sentence: 'Не вистачає: Балансувальний провід 500 шт',
            }),
        );
        renderForm({ lastCustomer: 'ТОВ «Дніпро-Енерго»' });
        await user.click(
            await screen.findByRole('button', { name: 'Додати PRO-3S4P-21700-EVE50E' }),
        );
        await user.type(screen.getByLabelText('Кількість, шт'), '1000');
        await user.click(screen.getByRole('button', { name: 'Перевірити склад' }));
        expect(
            await screen.findByRole('button', { name: 'Розмістити попри нестачу' }),
        ).toBeInTheDocument();

        await user.type(screen.getByLabelText('Кількість, шт'), '0');
        expect(
            screen.getByText('Вироби змінилися після перевірки — перевірте склад ще раз.'),
        ).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Розмістити замовлення' })).toBeInTheDocument();
    });

    it('groups the picker by cell maker, «Інші» last, and narrows on search', async () => {
        const user = userEvent.setup();
        renderForm();
        const eve = await screen.findByRole('region', { name: 'EVE' });
        const others = screen.getByRole('region', { name: 'Інші' });
        expect(eve.compareDocumentPosition(others) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

        await user.type(screen.getByLabelText('Пошук виробу'), '50pl');
        expect(screen.getByText('PRO-8S4P-21700-EVE50PL')).toBeInTheDocument();
        expect(screen.queryByText('PRO-3S4P-21700-EVE50E')).not.toBeInTheDocument();
        await user.clear(screen.getByLabelText('Пошук виробу'));
        await user.type(screen.getByLabelText('Пошук виробу'), 'zzz');
        expect(screen.getByText('Нічого не знайдено за «zzz».')).toBeInTheDocument();
    });

    it("shows the server's refusal in place and keeps the form", async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.place).mockRejectedValue(
            new ApiError(422, { detail: 'Додайте хоча б один виріб' }),
        );
        const { onSaved } = renderForm({ lastCustomer: 'ТОВ «Дніпро-Енерго»' });
        await screen.findByRole('region', { name: 'EVE' });
        await user.click(screen.getByRole('button', { name: 'Розмістити замовлення' }));

        expect(await screen.findByRole('alert')).toHaveTextContent('Додайте хоча б один виріб');
        expect(onSaved).not.toHaveBeenCalled();
        expect(screen.getByLabelText('Замовник')).toHaveValue('ТОВ «Дніпро-Енерго»');
    });

    it('refuses a file over 5 MB before anything is sent', async () => {
        const user = userEvent.setup();
        renderForm();
        await screen.findByRole('region', { name: 'EVE' });
        const big = new File([new Uint8Array(5 * 1024 * 1024 + 1)], 'scan.pdf', {
            type: 'application/pdf',
        });
        await user.upload(screen.getByLabelText('Файл до замовлення'), big);

        expect(screen.getByRole('alert')).toHaveTextContent(
            'scan.pdf: файл до 5 МБ — зменште його або зробіть PDF.',
        );
        expect(screen.queryByText('scan.pdf')).not.toBeInTheDocument();
    });

    it('names a file that failed after the order stood', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.place).mockResolvedValue(orderDetail({ id: 41 }));
        vi.mocked(ordersApi.attach).mockRejectedValue(
            new ApiError(415, { detail: 'Файл має бути PDF, зображенням або документом Office' }),
        );
        const { onSaved } = renderForm({ lastCustomer: 'ТОВ «Дніпро-Енерго»' });
        await user.click(
            await screen.findByRole('button', { name: 'Додати PRO-3S4P-21700-EVE50E' }),
        );
        await user.type(screen.getByLabelText('Кількість, шт'), '10');
        const invoice = new File(['%PDF-1.7'], 'накладна.pdf', { type: 'application/pdf' });
        await user.upload(screen.getByLabelText('Файл до замовлення'), invoice);
        expect(screen.getByText('накладна.pdf')).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Розмістити замовлення' }));

        await waitFor(() =>
            expect(onSaved).toHaveBeenCalledWith(41, [
                'накладна.pdf: Файл має бути PDF, зображенням або документом Office',
            ]),
        );
        expect(ordersApi.attach).toHaveBeenCalledWith(41, invoice, 'invoice');
    });

    it('corrects an order with its explanation, the made count beside the row', async () => {
        const user = userEvent.setup();
        vi.mocked(ordersApi.get).mockResolvedValue(
            orderDetail({
                id: 12,
                due_date: null,
                items: [orderItem({ quantity: 1000, made: 3 })],
            }),
        );
        vi.mocked(ordersApi.correct).mockResolvedValue(orderDetail({ id: 12 }));
        const { onSaved } = renderForm({ orderId: 12 });

        expect(
            await screen.findByText('уже виготовлено 3 — менше вказати не можна'),
        ).toBeInTheDocument();
        const quantity = screen.getByLabelText('Кількість, шт');
        await user.clear(quantity);
        await user.type(quantity, '1500');
        await user.type(screen.getByLabelText('Пояснення до зміни'), 'Днiпро додав партію');
        expect(screen.queryByText('Файли')).not.toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Зберегти зміни' }));

        await waitFor(() => expect(onSaved).toHaveBeenCalledWith(12, []));
        expect(ordersApi.correct).toHaveBeenCalledWith(12, {
            customer: 'ТОВ «Дніпро-Енерго»',
            external_number: null,
            due_date: null,
            note: '',
            items: [{ battery_id: 7, quantity: 1500 }],
            change_note: 'Днiпро додав партію',
        });
    });
});
