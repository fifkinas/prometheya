import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import type { StationOrder, StationOrderItem } from '@/api/production.api';
import { sentence } from '@/test/text';
import OrderPicker from './OrderPicker';

function item(
    batteryId: number,
    article: string,
    quantity: number,
    made: number,
): StationOrderItem {
    return {
        battery_id: batteryId,
        article,
        quantity,
        made,
        remaining: Math.max(0, quantity - made),
        battery: null,
    };
}

function order(id: number, items: StationOrderItem[]): StationOrder {
    return {
        id,
        customer: 'ТОВ «Дніпро»',
        external_number: null,
        due_date: null,
        stock: null,
        items,
    };
}

describe('OrderPicker («У-8»)', () => {
    it('a printed article is not a button', async () => {
        const onPick = vi.fn();
        render(
            <OrderPicker
                orders={[
                    order(12, [item(7, '13S4P Ebike', 100, 100), item(9, '16S2P Scooter', 40, 10)]),
                ]}
                selectedKey={null}
                onPick={onPick}
            />,
        );

        expect(screen.queryByRole('button', { name: /13S4P Ebike/ })).not.toBeInTheDocument();
        expect(screen.getByTestId('order-item-printed')).toHaveTextContent(
            '13S4P Ebikeнадруковано все - 100 з 100',
        );
        await userEvent.click(screen.getByRole('button', { name: /16S2P Scooter/ }));
        expect(onPick).toHaveBeenCalledTimes(1);
        expect(onPick.mock.calls[0]?.[1]).toMatchObject({ battery_id: 9 });
    });

    it('folds the orders printed in full into one quiet line at the foot', () => {
        render(
            <OrderPicker
                orders={[
                    order(12, [item(7, '13S4P Ebike', 100, 100)]),
                    order(13, [item(9, '16S2P Scooter', 40, 10)]),
                    order(14, [item(9, '16S2P Scooter', 5, 6)]),
                ]}
                selectedKey={null}
                onPick={vi.fn()}
            />,
        );

        expect(
            screen.getByText(
                sentence('Надруковано повністю, чекають наступних етапів: № 12, № 14'),
            ),
        ).toBeInTheDocument();
        const titled = (id: number) =>
            screen
                .queryAllByText(sentence(`№ ${String(id)}`))
                .filter((el) => el.parentElement?.textContent?.startsWith('Замовлення'));
        expect(titled(13)).toHaveLength(1);
        expect(titled(12)).toHaveLength(0);
    });
});
