import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import PlantAnswer from './PlantAnswer';
import { OrderCheckSchema, type OrderCheck } from '@/api/orders.api';
import { stockAnswer, stockLine } from '@/test/orders';
import { sentence } from '@/test/text';

/**
 * «Завод відповідає» («У-9a», amendments A and C): the four date sentences,
 * the late-order line, and the shelf folded when it is enough, open when it
 * is not, as blocks on a phone.
 */

function check(overrides: Partial<OrderCheck> = {}, clean: string | null = null): OrderCheck {
    return {
        ...stockAnswer(),
        eta: {
            state: 'estimate',
            days: 9,
            hours: 4,
            at: '2026-12-12',
            bottleneck: 'soldered',
            stages: [],
            articles: [],
            ahead: [],
            ...(clean === null ? {} : { clean_due: clean }),
        },
        queue: { ahead: [], late: [] },
        ...overrides,
    };
}

function draw(answer: OrderCheck, due: string | null) {
    const onSetDue = vi.fn();
    render(<PlantAnswer state={{ kind: 'answer', check: answer }} due={due} onSetDue={onSetDue} />);
    return onSetDue;
}

describe('PlantAnswer — the date (amendment A)', () => {
    it('clean: the date and the slowest stage, no act', () => {
        draw(check(), '2026-12-14');
        expect(screen.getByText(/Завод закінчить це замовлення ≈ 12\.12/)).toBeInTheDocument();
        expect(screen.getByText('найповільніший етап — паяння')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Поставити термін/ })).not.toBeInTheDocument();
    });

    it('a term the plant cannot make names the nearest clean one and offers it', async () => {
        const onSetDue = draw(check({}, '2026-12-15'), '2026-12-01');
        expect(screen.getByRole('status')).toHaveTextContent(
            'До 01.12 завод не встигне.Найближчий термін без запізнень — 15.12.',
        );
        await userEvent.click(screen.getByRole('button', { name: 'Поставити термін 15.12' }));
        expect(onSetDue).toHaveBeenCalledWith('2026-12-15');
    });

    it('no term: the plain end-of-queue sentence, the slowest stage, its date as the act — no warning', async () => {
        const onSetDue = draw(check(), null);
        expect(
            screen.getByText(/Без терміну замовлення стає в кінець черги: ≈ 12\.12/),
        ).toBeInTheDocument();
        expect(screen.getByText('найповільніший етап — паяння')).toBeInTheDocument();
        // No term is not a warning: no tone box anywhere in the answer.
        expect(screen.queryByRole('status')).not.toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Поставити термін 12.12' }));
        expect(onSetDue).toHaveBeenCalledWith('2026-12-12');
    });

    it('in time, but another order is pushed late: one line per order, then the clean term', () => {
        draw(
            check(
                {
                    queue: {
                        ahead: [38, 40],
                        late: [{ id: 40, at: '2026-12-04', due_date: '2026-12-01' }],
                    },
                },
                '2026-12-18',
            ),
            '2026-12-14',
        );
        expect(
            screen.getByText(
                sentence(
                    'З терміном 14.12 замовлення № 40 буде готове ≈ 04.12 — пізніше свого терміну 01.12.',
                ),
            ),
        ).toBeInTheDocument();
        expect(screen.getByText('Найближчий термін без запізнень — 18.12.')).toBeInTheDocument();
        expect(screen.getAllByRole('button', { name: 'Поставити термін 18.12' })).toHaveLength(1);
    });
});

describe('PlantAnswer — the shelf (amendment C)', () => {
    const original = window.matchMedia;
    afterEach(() => {
        window.matchMedia = original;
    });

    it('enough: one sentence, the table folded behind «Показати залишки»', async () => {
        draw(check(), '2026-12-14');
        expect(screen.getByText('Складу вистачає')).toBeInTheDocument();
        expect(screen.queryByRole('table')).not.toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Показати залишки' }));
        expect(screen.getByRole('table')).toBeInTheDocument();
    });

    it('short or unknown: the table opens by itself', () => {
        draw(
            check({
                status: 'short',
                lines: [stockLine({ needed: 5400, in_stock: 5000, short: 400 })],
                sentence: 'Не вистачає: Балансувальний провід — 400 шт',
            }),
            '2026-12-14',
        );
        expect(screen.getByRole('table')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Сховати залишки' })).toBeInTheDocument();
    });

    it('under 640 px the lines are blocks with labelled numbers, the shortage in its word', () => {
        window.matchMedia = vi.fn((query: string) => ({
            matches: query === '(max-width: 639px)',
            media: query,
            onchange: null,
            addListener: vi.fn(),
            removeListener: vi.fn(),
            addEventListener: vi.fn(),
            removeEventListener: vi.fn(),
            dispatchEvent: vi.fn(),
        }));
        draw(
            check({
                status: 'short',
                lines: [stockLine({ needed: 5400, in_stock: 5000, short: 400 })],
                sentence: 'Не вистачає: Балансувальний провід — 400 шт',
            }),
            '2026-12-14',
        );
        expect(screen.queryByRole('table')).not.toBeInTheDocument();
        const blocks = screen.getByRole('list', { name: 'Комплектуючі' });
        expect(blocks).toHaveTextContent('Балансувальний провід');
        // Every labelled number is one unbreakable group with its «·» in front,
        // hidden from a screen reader; the row clips the one that opens a line.
        for (const text of [/^Потрібно 5\s400 шт$/, /^На складі 5\s000 шт$/]) {
            const group = within(blocks).getByText(text).parentElement;
            expect(group).toHaveClass('dot-row-group');
            expect(group?.firstElementChild).toHaveAttribute('aria-hidden', 'true');
        }
        const short = within(blocks).getByText(/^Не вистачає 400 шт$/);
        expect(short).toHaveClass('text-danger');
        expect(short.parentElement).toHaveClass('dot-row-group');
    });
});

describe('PlantAnswer — counted by the cells alone («Ж-10» E5)', () => {
    const PARTIAL = 'Перевірено тільки елементи — решту складу виробу не внесено.';

    it('a card counted by its cells line alone: the form says only the cells were checked', () => {
        draw(check({ partial: true }), '2026-12-14');
        expect(screen.getByText('Складу вистачає')).toBeInTheDocument();
        expect(screen.getByText(PARTIAL)).toBeInTheDocument();
    });

    it('a whole answer adds nothing', () => {
        draw(check({ partial: false }), '2026-12-14');
        expect(screen.queryByText(PARTIAL)).not.toBeInTheDocument();
    });

    it('an answer without the new field still parses and adds nothing', () => {
        const raw: Record<string, unknown> = { ...stockAnswer() };
        delete raw.partial;
        const parsed = OrderCheckSchema.parse(raw);
        expect(parsed.partial).toBeUndefined();
        draw(check(parsed), '2026-12-14');
        expect(screen.queryByText(PARTIAL)).not.toBeInTheDocument();
        expect(OrderCheckSchema.parse({ ...raw, partial: true }).partial).toBe(true);
    });
});
