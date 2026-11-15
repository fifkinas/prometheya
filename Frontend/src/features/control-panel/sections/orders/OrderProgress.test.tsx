import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import {
    OrderDetailSchema,
    OrderSchema,
    readiness,
    type OrderBar,
    type OrderEta,
} from '@/api/orders.api';
import { order, orderDetail, orderItem } from '@/test/orders';

import { durationWords, etaSentence } from './etaWords';
import { EtaBlock, OrderProgress } from './OrderProgress';
import { SEGMENT_FLOOR_PX, barSegments, segmentWidths } from './stageBar';

/**
 * The bar and the date of an order («У-3», «У-3a»).
 *
 * Pinned: the bar is the server's weighted percent with the ready count beside
 * it, so both truths show; the stage line names what is past each stage and
 * the spoiled packs only when there are some; the date says «невідомо» rather
 * than guess, names the bottleneck, and its basis names the orders ahead by the
 * words every screen uses («№ 11»).
 */

const PASSED = { assembled: 820, welded: 410, soldered: 340, testing: 312 };

function estimate(overrides: Partial<Extract<OrderEta, { state: 'estimate' }>> = {}): OrderEta {
    return {
        state: 'estimate',
        days: 3.5,
        hours: 28,
        at: '2026-10-08',
        bottleneck: 'soldered',
        stages: [
            {
                stage: 'welded',
                packs_left: 1090,
                work_seconds: 36000,
                ahead_seconds: 0,
                output_seconds_a_day: 28800,
                packs_a_day: 400,
                days: 1.25,
            },
            {
                stage: 'soldered',
                packs_left: 1160,
                work_seconds: 72000,
                ahead_seconds: 18000,
                output_seconds_a_day: 25714,
                packs_a_day: 380,
                days: 3.5,
            },
        ],
        articles: [
            {
                battery_id: 3,
                stages: {
                    assembled: { minutes: 1.8, measured: true },
                    welded: { minutes: 2.3, measured: false },
                    soldered: { minutes: 4.1, measured: true },
                    testing: null,
                },
            },
        ],
        ahead: [11, 9],
        ...overrides,
    };
}

describe('OrderProgress', () => {
    it('draws the weighted percent with the ready count beside it', () => {
        render(<OrderProgress percent={62.5} ready={312} total={1500} passed={PASSED} />);
        const bar = screen.getByRole('progressbar');
        expect(bar).toHaveAttribute('aria-valuenow', '62.5');
        // uk-UA groups thousands with a no-break space.
        expect(bar.getAttribute('aria-valuetext')).toMatch(/^62,5 %, готово 312 з 1\s500$/);
        expect(screen.getByText('Виконано 62,5 %')).toBeInTheDocument();
        expect(
            screen.getByText('холдер 820 · зварено 410 · спаяно 340 · ВТК 312'),
        ).toBeInTheDocument();
    });

    it('names the spoiled packs only when there are some', () => {
        const { rerender } = render(
            <OrderProgress
                percent={10}
                ready={0}
                total={100}
                passed={PASSED}
                spoiled={{ defect: 6, discarded: 0, scrapped: 1 }}
            />,
        );
        expect(screen.getByText(/ВТК 312 · брак 6 · списано 1$/)).toBeInTheDocument();
        expect(screen.queryByText(/викинуто/)).not.toBeInTheDocument();

        rerender(<OrderProgress percent={10} ready={0} total={100} spoiled={{ defect: 0 }} />);
        expect(screen.queryByText(/брак/)).not.toBeInTheDocument();
    });

    it('falls back to ready over total when the server sends no percent', () => {
        render(<OrderProgress ready={1} total={3} />);
        expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '33.3');
    });

    it('explains what a quarter is only where asked', () => {
        render(<OrderProgress percent={25} ready={0} total={4} explain />);
        expect(screen.getByText(/Кожен етап — чверть пакета/)).toBeInTheDocument();
    });
});

/** The director's sample on the approved picture (Z0, Z2), as `core/eta.StageBar.view` sends it. */
const SAMPLE_BAR: OrderBar = {
    quantity: 4500,
    done: 3000,
    waiting: [
        { stage: 'soldered', next: 'ready', packs: 200 },
        { stage: 'welded', next: 'soldered', packs: 100 },
        { stage: 'assembled', next: 'welded', packs: 150 },
    ],
    idle: 1050,
    passed: { assembled: 3450, welded: 3300, soldered: 3200, ready: 3000 },
};
const SAMPLE_SHARES = { assembled: 76.7, welded: 73.3, soldered: 71.1, ready: 66.7 };

function segments(): string[] {
    return [...document.querySelectorAll('[data-segment]')].map(
        (node) => node.getAttribute('data-segment') ?? '',
    );
}

describe('OrderProgress by stage («ЗВ-2a»)', () => {
    it('draws one segment per stage, most finished first, and a row per stage', () => {
        render(
            <OrderProgress
                variant="page"
                percent={71.9}
                ready={3000}
                total={4500}
                bar={SAMPLE_BAR}
                stagePercent={SAMPLE_SHARES}
                routeStages={['assembled', 'welded', 'soldered', 'ready']}
                unscanned=""
            />,
        );
        expect(screen.getByText('Виконано 71,9 %')).toBeInTheDocument();
        expect(segments()).toEqual([
            'done',
            'past-soldered',
            'past-welded',
            'past-assembled',
            'idle',
        ]);
        const rows = screen.getAllByRole('listitem').map((li) => li.textContent);
        expect(rows).toEqual([
            expect.stringMatching(/^Холдер3\s45076,7 %чекають зварювання 150$/),
            expect.stringMatching(/^Зварено3\s30073,3 %чекають паяння 100$/),
            expect.stringMatching(/^Спаяно3\s20071,1 %чекають ВТК 200$/),
            expect.stringMatching(/^ВТК3\s00066,7 %готово$/),
            expect.stringMatching(/^Не розпочато1\s050$/),
        ]);
        expect(screen.queryByText(/не скануємо/)).not.toBeInTheDocument();
    });

    it('names every shown stage with its packs to a screen reader', () => {
        render(<OrderProgress percent={71.9} ready={3000} total={4500} bar={SAMPLE_BAR} />);
        const bar = screen.getByRole('progressbar');
        expect(bar).toHaveAttribute('aria-valuenow', '71.9');
        expect(bar.getAttribute('aria-valuetext')).toMatch(
            /^Виконано 71,9 %: готово 3\s000; спаяно, чекає ВТК 200; зварено, чекає паяння 100; у холдері, чекає зварювання 150; не розпочато 1\s050$/,
        );
    });

    it('says «ще не розпочато» over an empty track — no rows of zeros, no 0 %', () => {
        const empty: OrderBar = {
            quantity: 40,
            done: 0,
            waiting: [
                { stage: 'soldered', next: 'ready', packs: 0 },
                { stage: 'welded', next: 'soldered', packs: 0 },
                { stage: 'assembled', next: 'welded', packs: 0 },
            ],
            idle: 40,
            passed: { assembled: 0, welded: 0, soldered: 0, ready: 0 },
        };
        render(<OrderProgress variant="page" percent={0} ready={0} total={40} bar={empty} />);
        expect(screen.getByText('Ще не розпочато')).toBeInTheDocument();
        expect(screen.queryByText(/0 %/)).not.toBeInTheDocument();
        expect(screen.queryAllByRole('listitem')).toHaveLength(0);
        expect(segments()).toEqual(['idle']);
        expect(screen.getByRole('progressbar')).toHaveAttribute(
            'aria-valuetext',
            'ще не розпочато',
        );
    });

    it('draws one full green bar at a hundred', () => {
        const full: OrderBar = {
            quantity: 10,
            done: 10,
            waiting: [{ stage: 'assembled', next: 'ready', packs: 0 }],
            idle: 0,
            passed: { assembled: 10, ready: 10 },
        };
        render(<OrderProgress percent={100} ready={10} total={10} bar={full} />);
        expect(segments()).toEqual(['done']);
        expect(document.querySelector('[data-segment="done"]')).toHaveClass('bg-stage-ready');
    });

    it('draws no bar for a cancelled order', () => {
        const { container } = render(
            <OrderProgress cancelled percent={50} ready={1} total={2} bar={SAMPLE_BAR} />,
        );
        expect(container).toBeEmptyDOMElement();
    });

    it('shows the ticked stages only, and the rest in one muted line', () => {
        const short: OrderBar = {
            quantity: 20,
            done: 2,
            waiting: [{ stage: 'assembled', next: 'ready', packs: 8 }],
            idle: 10,
            passed: { assembled: 10, ready: 2 },
        };
        render(
            <OrderProgress
                variant="page"
                percent={30}
                ready={2}
                total={20}
                bar={short}
                stagePercent={{ assembled: 50, ready: 10 }}
                routeStages={['assembled', 'ready']}
                unscanned="Зварювання · Паяння"
            />,
        );
        const rows = screen.getAllByRole('listitem').map((li) => li.textContent);
        expect(rows).toEqual(['Холдер1050 %чекають ВТК 8', 'ВТК210 %готово', 'Не розпочато10']);
        expect(screen.getByText('не скануємо: Зварювання · Паяння')).toBeInTheDocument();
        expect(screen.getByRole('progressbar').getAttribute('aria-valuetext')).toBe(
            'Виконано 30 %: готово 2; у холдері, чекає ВТК 8; не розпочато 10',
        );
    });

    it('names the spoiled packs outside the bar only when there are some', () => {
        const { rerender } = render(
            <OrderProgress
                percent={71.9}
                ready={3000}
                total={4500}
                bar={SAMPLE_BAR}
                spoiled={{ defect: 6, scrapped: 0 }}
            />,
        );
        expect(screen.getByText('брак 6')).toBeInTheDocument();
        rerender(
            <OrderProgress
                percent={71.9}
                ready={3000}
                total={4500}
                bar={SAMPLE_BAR}
                spoiled={{ defect: 0 }}
            />,
        );
        expect(screen.queryByText(/брак/)).not.toBeInTheDocument();
    });

    it('draws the thin bar of an article line with its percent', () => {
        render(
            <OrderProgress
                variant="thin"
                percent={71.9}
                ready={3000}
                total={4500}
                bar={SAMPLE_BAR}
            />,
        );
        expect(screen.getByRole('progressbar', { name: 'Хід виробу' })).toBeInTheDocument();
        expect(screen.getByText('71,9 %')).toBeInTheDocument();
    });

    it('keeps the single bar of «У-3» for an older server without `bar`', () => {
        render(<OrderProgress percent={62.5} ready={312} total={1500} passed={PASSED} />);
        expect(segments()).toEqual([]);
        expect(
            screen.getByText('холдер 820 · зварено 410 · спаяно 340 · ВТК 312'),
        ).toBeInTheDocument();
    });
});

describe('the 3 px floor (P-99a §11)', () => {
    it('keeps one pack of 4 500 visible on a 160 px bar, the widest giving way', () => {
        const widths = segmentWidths([1, 4499], 160);
        expect(widths[0]).toBe(SEGMENT_FLOOR_PX);
        // One gap of 2 px between the two; the total never changes.
        expect((widths[0] ?? 0) + (widths[1] ?? 0)).toBeCloseTo(158, 6);
    });

    it('leaves an empty segment at zero and spends no gap on it', () => {
        const widths = segmentWidths([0, 30, 0, 10], 100);
        expect(widths[0]).toBe(0);
        expect(widths[2]).toBe(0);
        expect((widths[1] ?? 0) + (widths[3] ?? 0)).toBeCloseTo(98, 6);
        expect(widths[1]).toBeCloseTo(73.5, 6);
    });

    it('measures nothing before the bar has a width', () => {
        expect(segmentWidths([1, 2], 0)).toEqual([0, 0]);
    });
});

describe('the date', () => {
    it('counts working time eight hours a day', () => {
        expect(durationWords(28)).toBe('3 дні 4 год');
        expect(durationWords(5.4)).toBe('5 год');
        expect(durationWords(8)).toBe('1 день');
        expect(durationWords(0.3)).toBe('менше години');
    });

    it('says the three answers in words', () => {
        expect(etaSentence(estimate())).toBe(
            '≈ 3 дні 4 год — до 08.10.2026 · вузьке місце — паяння',
        );
        expect(
            etaSentence({ state: 'unknown', unknown_stage: 'soldered', articles: [], ahead: [] }),
        ).toBe('Термін ще не порахувати: темп паяння ще не виміряно');
        expect(etaSentence({ state: 'done', articles: [] })).toBe('Усе пройшло ВТК');
        // «ЗВ-0a»: a short route is done at its own last stage.
        expect(etaSentence({ state: 'done', articles: [], last: 'assembled' })).toBe(
            'Усе пройшло збирання',
        );
    });

    it('opens its basis: the queue, the bottleneck, the minutes per article', async () => {
        const user = userEvent.setup();
        render(
            <EtaBlock eta={estimate()} items={[orderItem({ battery_id: 3, article: '3S4P' })]} />,
        );

        await user.click(screen.getByText('На чому базується'));
        expect(screen.getByText('Перед ним у черзі: № 11, № 9.')).toBeInTheDocument();
        const slowest = screen.getByText('вузьке місце').closest('tr');
        expect(slowest).toHaveTextContent('паяння');
        expect(slowest).toHaveTextContent('1 160 шт');
        expect(screen.getByRole('rowheader', { name: '3S4P' }).closest('tr')).toHaveTextContent(
            '1,8 хв2,3 хв*4,1 хв—',
        );
        expect(screen.getByText(/менше 20 вимірів, взято середнє по дільниці/)).toBeInTheDocument();
    });

    it('says nothing is ahead when the queue is empty', async () => {
        const user = userEvent.setup();
        render(
            <EtaBlock
                eta={{ state: 'unknown', unknown_stage: 'assembled', articles: [], ahead: [] }}
                items={[]}
            />,
        );
        expect(screen.getByText(/темп збирання ще не виміряно/)).toHaveClass('text-warning');
        await user.click(screen.getByText('На чому базується'));
        expect(screen.getByText('Перед ним у черзі замовлень немає.')).toBeInTheDocument();
    });
});

describe('readiness («ЗВ-0a»)', () => {
    it('reads an order from an older server as counted by «ВТК» on the full route', () => {
        const parsed = OrderSchema.parse(order());
        expect(parsed.route_full).toBeUndefined();
        expect(readiness(parsed)).toEqual({
            stage: 'ready',
            word: 'ВТК',
            full: true,
            shippedStage: null,
        });
    });

    it('passes the server answer through when it is there', () => {
        expect(
            readiness(
                order({
                    ready_stage: 'assembled',
                    ready_stage_word: 'Збірка',
                    route_full: false,
                    shipped_stage: 'assembled',
                }),
            ),
        ).toEqual({ stage: 'assembled', word: 'Збірка', full: false, shippedStage: 'assembled' });
    });
});

describe('the sent packs on the bar («ЗВ-1», P-99 §6)', () => {
    it('draws them neutral at the far left of done, with their number in a row', () => {
        render(
            <OrderProgress
                variant="page"
                percent={71.9}
                ready={3000}
                total={4500}
                bar={{ ...SAMPLE_BAR, shipped: 1000 }}
                stagePercent={SAMPLE_SHARES}
                routeStages={['assembled', 'welded', 'soldered', 'ready']}
                unscanned=""
            />,
        );
        expect(segments()).toEqual([
            'shipped',
            'done',
            'past-soldered',
            'past-welded',
            'past-assembled',
            'idle',
        ]);
        const sent = document.querySelector('[data-segment="shipped"]');
        expect(sent).toHaveClass('bg-ink-subtle');
        expect(sent?.className).not.toMatch(/bg-stage-/);
        expect(screen.getByText('Відправлено').closest('li')?.textContent).toMatch(
            /^Відправлено1\s000на полиці 2\s000$/,
        );
        expect(screen.getByRole('progressbar').getAttribute('aria-valuetext')).toMatch(
            /: відправлено 1\s000; готово, на полиці 2\s000; спаяно/,
        );
    });

    it('never draws more than six parts nor more sent than done', () => {
        const parts = barSegments({ ...SAMPLE_BAR, shipped: 9999 });
        expect(parts.length).toBeLessThanOrEqual(6);
        expect(parts[0]).toMatchObject({ key: 'shipped', packs: 3000 });
        expect(parts[1]).toMatchObject({ key: 'done', packs: 0 });
        expect(parts.reduce((sum, part) => sum + part.packs, 0)).toBe(4500);
    });

    it('draws no sent part when nothing went out or the server is older', () => {
        expect(barSegments({ ...SAMPLE_BAR, shipped: 0 }).map((s) => s.key)).not.toContain(
            'shipped',
        );
        expect(barSegments(SAMPLE_BAR)[0]).toMatchObject({ key: 'done', words: 'готово' });
    });
});

describe('the order answer («ЗВ-1»)', () => {
    it('reads an older answer without the shipment numbers', () => {
        expect(OrderSchema.safeParse(order()).success).toBe(true);
        const old = OrderDetailSchema.parse(orderDetail());
        expect(old.shipments).toBeUndefined();
        expect(old.acts.may_send).toBeUndefined();
    });

    it('reads the new numbers, the shipments and the new acts', () => {
        const parsed = OrderDetailSchema.parse({
            ...orderDetail({
                items: [
                    orderItem({
                        item_id: 41,
                        shipped: 300,
                        on_shelf: 12,
                        remaining: 1200,
                        sendable: 12,
                    }),
                ],
                acts: {
                    may_edit: true,
                    may_cancel: true,
                    may_ship: false,
                    ship_refusal: null,
                    may_send: true,
                    send_refusal: null,
                    may_void: true,
                },
                shipments: [
                    {
                        id: 5,
                        item_id: 41,
                        article: 'PRO-3S4P-21700-EVE50E',
                        quantity: 300,
                        shipped_at: '2026-11-14T10:00:00+02:00',
                        shipped_by_name: 'Директор Заводу',
                        note: null,
                        voided_at: null,
                        voided_by_name: null,
                        void_reason: null,
                    },
                ],
            }),
            shipped: 300,
            on_shelf: 12,
            remaining: 1200,
            bar: { ...SAMPLE_BAR, shipped: 300 },
        });
        expect(parsed.items[0]?.sendable).toBe(12);
        expect(parsed.bar?.shipped).toBe(300);
        expect(parsed.shipments?.[0]?.quantity).toBe(300);
        expect(parsed.acts.may_send).toBe(true);
    });
});
