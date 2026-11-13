import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import { OrderSchema, readiness, type OrderEta } from '@/api/orders.api';
import { order, orderItem } from '@/test/orders';

import { durationWords, etaSentence } from './etaWords';
import { EtaBlock, OrderProgress } from './OrderProgress';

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
