import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import OrdersCard from './OrdersCard';
import * as fx from './overviewFixtures';
import { answered, failed } from './testQuery';
import { sentence } from '@/test/text';

const TODAY = '2026-11-06';

describe('OrdersCard', () => {
    it('lists the orders in work nearest due first, with «x з y» and the due date', async () => {
        const onOpenAll = vi.fn();
        render(<OrdersCard orders={answered(fx.orders())} today={TODAY} onOpenAll={onOpenAll} />);
        const rows = screen.getAllByRole('listitem');
        const second = rows[1];
        if (!second) throw new Error('fewer than two rows');
        expect(rows.map((row) => row.textContent?.replace(/\s/g, ' ').slice(0, 5))).toEqual([
            '№ 423',
            '№ 418',
            '№ 421',
        ]);
        // The number is an `OrderNo` («У-9a» wave 2): «№» in the sans face, the
        // digits in Plex Mono with tabular figures, read with the customer.
        const number = within(second).getByText(sentence('№ 418'));
        expect(within(number).getByText('№')).toHaveClass('font-sans');
        expect(within(number).getByText('418')).toHaveClass('font-mono', 'tabular-nums');
        expect(number).not.toHaveClass('font-mono');
        expect(number.parentElement).toHaveTextContent('№ 418 · ФОП Гнатюк');
        expect(within(second).getByText('PRO-8S4P-21700-50S')).toHaveClass('font-mono');
        expect(within(second).getByText('PRO-8S4P-21700-50S')).toBeInTheDocument();
        expect(within(second).getByText('164 з 200')).toBeInTheDocument();
        expect(within(second).getByText('до 08.11')).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Усі замовлення' }));
        expect(onOpenAll).toHaveBeenCalledOnce();
    });

    it('draws a row without «x з y» when the order carries no count to say', () => {
        const first = fx.orders().find((o) => o.id === 418);
        if (!first) throw new Error('the fixture lost order 418');
        const bare = {
            ...first,
            total: 0,
            ready: 0,
            items: [],
            percent: undefined,
            due_date: null,
        };
        render(<OrdersCard orders={answered([bare])} today={TODAY} />);
        const row = screen.getByRole('listitem');
        expect(row).toHaveTextContent('№ 418 · ФОП Гнатюк');
        expect(row).not.toHaveTextContent(' з ');
        expect(row).not.toHaveTextContent('до ');
    });

    it('draws no «Усі замовлення» when the panel gave no way there', () => {
        render(<OrdersCard orders={answered(fx.orders())} today={TODAY} />);
        expect(screen.queryByRole('button', { name: 'Усі замовлення' })).not.toBeInTheDocument();
    });

    it('says there are no orders in work', () => {
        render(<OrdersCard orders={answered([])} today={TODAY} />);
        expect(screen.getByText('Замовлень у роботі немає.')).toBeInTheDocument();
    });

    it('names a failed read', () => {
        render(<OrdersCard orders={failed()} today={TODAY} />);
        expect(screen.getByRole('alert')).toHaveTextContent(
            'Сервер не відповів: замовлення не прочитано.',
        );
    });
});

describe('OrdersCard with a body that is not a list', () => {
    it('says there are no orders instead of throwing', () => {
        render(
            <OrdersCard
                orders={answered({ status: 'success' } as unknown as ReturnType<typeof fx.orders>)}
                today="2026-11-06"
            />,
        );
        expect(screen.getByRole('region', { name: 'Замовлення в роботі' })).toBeInTheDocument();
    });
});
