import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { orderInsightApi } from '@/api/orderInsight.api';
import { ordersApi } from '@/api/orders.api';
import { batteryInsight } from '@/test/batteryInsight';
import { stockAnswer, stockLine } from '@/test/orders';

import { ArticleName } from '../ArticleName';
import { BatteryPages } from './BatteryPages';

vi.mock('@/api/orderInsight.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/orderInsight.api')>();
    return { ...actual, orderInsightApi: { trend: vi.fn(), battery: vi.fn() } };
});
vi.mock('@/api/orders.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/orders.api')>();
    return { ...actual, ordersApi: { articles: vi.fn() } };
});

/**
 * «ЗВ-14»: the battery's page at an address of its own.
 *
 * What is pinned: a press on an article opens it and «Назад», the browser's and
 * the page's, gives the list back as it stood; a link sent to somebody opens
 * the same page; and a block with nothing behind it says so, with the cause.
 */

const onCatalog = vi.fn();

function open(at = '/panel/production/orders') {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const router = createMemoryRouter(
        [
            {
                path: '*',
                element: (
                    <BatteryPages
                        backLabel="До замовлень"
                        order={(id, leave) => (
                            <button type="button" onClick={leave}>
                                Замовлення {id}, назад
                            </button>
                        )}
                        onCatalog={onCatalog}
                    >
                        <input aria-label="Пошук" />
                        <ArticleName batteryId={7} article="PRO-3S4P-21700-EVE50PL-01" />
                    </BatteryPages>
                ),
            },
        ],
        { initialEntries: [at] },
    );
    render(
        <QueryClientProvider client={client}>
            <RouterProvider router={router} />
        </QueryClientProvider>,
    );
    return router;
}

describe('The battery’s page', () => {
    beforeEach(() => {
        vi.spyOn(window, 'scrollTo').mockImplementation(() => undefined);
        vi.mocked(ordersApi.articles).mockResolvedValue([]);
        vi.mocked(orderInsightApi.battery).mockReset().mockResolvedValue(batteryInsight());
    });

    it('opens by a press on an article, and gives the list back as it was left', async () => {
        const router = open();
        await userEvent.type(screen.getByLabelText('Пошук'), 'ВІМ');
        await userEvent.click(screen.getByRole('button', { name: 'PRO-3S4P-21700-EVE50PL-01' }));
        expect(
            await screen.findByRole('heading', { name: 'PRO-3S4P-21700-EVE50PL-01' }),
        ).toBeVisible();
        expect(router.state.location.search).toBe('?battery=7');
        expect(screen.getByLabelText('Пошук')).not.toBeVisible();

        await userEvent.click(screen.getByRole('button', { name: 'До замовлень' }));
        expect(router.state.location.search).toBe('');
        expect(screen.getByLabelText('Пошук')).toBeVisible();
        expect(screen.getByLabelText('Пошук')).toHaveValue('ВІМ');
    });

    it('an order opens from it and leads back to the battery', async () => {
        const router = open();
        await userEvent.click(screen.getByRole('button', { name: 'PRO-3S4P-21700-EVE50PL-01' }));
        await userEvent.click(await screen.findByRole('button', { name: /^№\s4$/ }));
        expect(router.state.location.search).toBe('?battery=7&order=4');
        await userEvent.click(screen.getByRole('button', { name: 'Замовлення 4, назад' }));
        expect(router.state.location.search).toBe('?battery=7');
    });

    it('a link opens it too, and then «Назад» goes to the list and not off the site', async () => {
        const router = open('/panel/production/orders?battery=7');
        await userEvent.click(await screen.findByRole('button', { name: 'До замовлень' }));
        expect(router.state.location.pathname).toBe('/panel/production/orders');
        expect(router.state.location.search).toBe('');
        expect(screen.getByLabelText('Пошук')).toBeVisible();
    });

    it('shows the numbers of each block, and the cause where there are none', async () => {
        open('/?battery=7');
        const block = (name: RegExp) => screen.findByRole('region', { name });
        const orders = within(await block(/У замовленнях/)).getAllByRole('row')[1]!;
        expect(orders).toHaveTextContent('ВІМСАП');
        expect(orders).toHaveTextContent('1 920');
        expect(orders).toHaveTextContent('31.12.2026');
        const made = await block(/Зроблено/);
        expect(made).toHaveTextContent('45 сьогодні до 14:05. Вчора не робили. За 7 днів 1 705.');
        expect(within(made).getByText('не робили')).toBeVisible();
        const tempo = await block(/Темп/);
        expect(tempo).toHaveTextContent('18 с на штуку');
        expect(tempo).toHaveTextContent('на 11 % вище норми');
        expect(tempo).toHaveTextContent('не сканували: зварювання, паяння і ВТК');
        const people = await block(/Хто робить сьогодні/);
        expect(people).toHaveTextContent('Працівника не вказано');
        expect(await block(/Склад/)).toHaveTextContent(
            'Ще не сформовано: у картці немає списку комплектуючих',
        );
        expect(await block(/Брак/)).toHaveTextContent(
            'Ще не сформовано: за 30 днів брак цього виробу ніхто не відмічав.',
        );
        expect(screen.getByText('Фото ще не додано')).toBeVisible();
        await userEvent.click(screen.getByRole('button', { name: 'До карток у «Каталозі»' }));
        expect(onCatalog).toHaveBeenCalled();
    });

    it('says how many packs the free stock is enough for, and what runs out first', async () => {
        vi.mocked(orderInsightApi.battery).mockResolvedValue(
            batteryInsight({
                stock: {
                    why: null,
                    data: stockAnswer({
                        lines: [
                            stockLine({ name: 'Провід', needed: 2, in_stock: 90, reserved: 10 }),
                        ],
                    }),
                },
            }),
        );
        open('/?battery=7');
        const stock = await screen.findByRole('region', { name: /Склад/ });
        expect(stock).toHaveTextContent('Вільного складу вистачить на 40 шт. Найменше: Провід.');
    });

    it('a battery that is gone says the server’s words', async () => {
        vi.mocked(orderInsightApi.battery).mockRejectedValue(
            new ApiError(404, { detail: 'Батарею не знайдено. Можливо, картку видалено' }),
        );
        open('/?battery=999');
        expect(await screen.findByRole('alert')).toHaveTextContent('Батарею не знайдено');
        expect(screen.getByRole('button', { name: 'До замовлень' })).toBeVisible();
    });
});
