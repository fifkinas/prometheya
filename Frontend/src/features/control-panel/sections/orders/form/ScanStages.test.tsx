import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import ScanStages from './ScanStages';
import { routeWords, unscannedWords } from './stageWords';
import { FULL_LINE, OrderSchema, orderRoute, type OrderRoute } from '@/api/orders.api';
import { orderDetail } from '@/test/orders';

/**
 * «Етапи зі сканером» in the order's form («ЗВ-5», P-183 S6).
 *
 * Pinned: five ticks in the line's order with the product's words; the
 * sentences composed from the ticks as they stand; the warning for an
 * unticked «ВТК» carries the mark and the words, never colour alone; the last
 * tick cannot be taken off and says why; the server's refusal stands at the
 * block; and an order from a server before the ticks reads as the whole line.
 */

const ASSEMBLY_AND_VTK: OrderRoute = {
    assembly: true,
    welding: false,
    soldering: false,
    testing: true,
    packing: false,
};

function draw(route: OrderRoute, error?: string) {
    const onChange = vi.fn();
    render(<ScanStages route={route} onChange={onChange} error={error} />);
    return { onChange };
}

describe('ScanStages', () => {
    it('draws five ticks in the line order with the product words', () => {
        draw(FULL_LINE);
        const boxes = screen.getAllByRole('checkbox');
        expect(boxes.map((box) => box.closest('label')?.textContent)).toEqual([
            'Збірка',
            'Зварювання',
            'Паяння',
            'ВТК',
            'Пакування',
        ]);
        expect(boxes.map((box) => (box as HTMLInputElement).checked)).toEqual([
            true,
            true,
            true,
            true,
            false,
        ]);
        expect(screen.getByRole('group', { name: 'Етапи зі сканером' })).toBeInTheDocument();
    });

    it('on the four work stages says only after which stage a pack may ship', () => {
        draw(FULL_LINE);
        expect(
            screen.getByText('Виріб готовий до відправки після етапу «ВТК».'),
        ).toBeInTheDocument();
        expect(screen.queryByText(/^Без позначки:/)).not.toBeInTheDocument();
        expect(screen.queryByText('Без «ВТК» вироби поїдуть без перевірки.')).toBeNull();
    });

    it('names the unticked work stages, never an unticked packing', () => {
        draw(ASSEMBLY_AND_VTK);
        expect(
            screen.getByText(
                "Без позначки: Зварювання · Паяння. Сканувати там можна, але це не обов'язково.",
            ),
        ).toBeInTheDocument();
        expect(unscannedWords({ ...FULL_LINE, packing: false })).toBe('');
        expect(routeWords({ ...FULL_LINE, packing: true })).toBe(
            'Збірка · Зварювання · Паяння · ВТК · Пакування',
        );
    });

    it('warns in words and with the mark when «ВТК» is unticked', () => {
        draw({ ...ASSEMBLY_AND_VTK, testing: false });
        const warning = screen.getByText('Без «ВТК» вироби поїдуть без перевірки.');
        const line = warning.closest('p');
        expect(line?.querySelector('svg')).not.toBeNull();
        expect(
            screen.getByText('Виріб готовий до відправки після етапу «Збірка».'),
        ).toBeInTheDocument();
        expect(
            screen.getByText(
                "Без позначки: Зварювання · Паяння · ВТК. Сканувати там можна, але це не обов'язково.",
            ),
        ).toBeInTheDocument();
    });

    it('packing ticked is the stage a pack ships after', () => {
        draw({ ...FULL_LINE, packing: true });
        expect(
            screen.getByText('Виріб готовий до відправки після етапу «Пакування».'),
        ).toBeInTheDocument();
    });

    it('the last tick cannot be taken off and says why; the others can', async () => {
        const user = userEvent.setup();
        const { onChange } = draw({ ...ASSEMBLY_AND_VTK, testing: false });
        const assembly = screen.getByRole('checkbox', { name: 'Збірка' });
        expect(assembly).toBeDisabled();
        expect(assembly).toHaveAttribute('title', 'Потрібен хоча б один етап');
        await user.click(assembly);
        expect(onChange).not.toHaveBeenCalled();

        await user.click(screen.getByRole('checkbox', { name: 'Паяння' }));
        expect(onChange).toHaveBeenCalledWith({
            assembly: true,
            welding: false,
            soldering: true,
            testing: false,
            packing: false,
        });
    });

    it('the server refusal stands at the block, which carries the anchor', () => {
        draw(FULL_LINE, 'Позначте хоча б один етап зі сканером');
        const block = document.getElementById('order-form-route');
        expect(block).not.toBeNull();
        const refusal = screen.getByRole('alert');
        expect(refusal).toHaveTextContent('Позначте хоча б один етап зі сканером');
        expect(screen.getByRole('group', { name: 'Етапи зі сканером' })).toHaveAttribute(
            'aria-describedby',
            refusal.id,
        );
    });

    it('an order without the ticks parses and reads as the whole line', () => {
        // The factory is an order as a server before «ЗВ-5» sent it: no `route`.
        const older = orderDetail({ id: 9 });
        expect('route' in older).toBe(false);
        const parsed = OrderSchema.parse(older);
        expect(parsed.route).toBeUndefined();
        expect(orderRoute(parsed)).toEqual(FULL_LINE);
        draw(orderRoute(parsed));
        expect(
            screen.getByText('Виріб готовий до відправки після етапу «ВТК».'),
        ).toBeInTheDocument();
        // A server that sends four ticks and no packing: packing reads unticked.
        const four = OrderSchema.parse({
            ...older,
            route: { assembly: true, welding: false, soldering: false, testing: true },
        });
        expect(orderRoute(four)).toEqual(ASSEMBLY_AND_VTK);
    });
});
