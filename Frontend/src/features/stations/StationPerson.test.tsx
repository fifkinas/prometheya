import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import type { StationDay, StationView } from '@/api/production.api';

import { makeStationView } from './stationFixtures';
import { decimalUk, overNormPieces, segmentFill } from './stationDayText';
import StationPerson from './StationPerson';

const BINDING = {
    seat_id: 1051,
    worker_id: 51,
    full_name: 'Коваленко Олег',
    post_label: 'Збиральник',
    photo_version: null,
    bound_at: '2026-11-07T05:55:00Z',
};

function seated(day: StationDay | null): StationView {
    return makeStationView({}, { binding: BINDING, day });
}

const DAY: StationDay = {
    percent: 68.4,
    runs: [
        {
            from: '08:00',
            to: '10:10',
            task: 'assembly',
            article: '3S4P',
            battery_id: 3,
            count: 30,
            percent: 40.2,
        },
        {
            from: '10:12',
            to: null,
            task: 'assembly',
            article: '8S4P',
            battery_id: 7,
            count: 19,
            percent: 28.2,
        },
    ],
    remaining: { count: 26, article: '8S4P', percent_left: 31.6 },
    norm_missing: false,
    norm: 82,
    done: 56,
    article: '8S4P',
    tempo_seconds: 360,
};

/** The fill of every segment of one cell, bottom first (the DOM order). */
function fills(cell: HTMLElement): number[] {
    return within(cell)
        .getAllByTestId('charge-segment')
        .map((seg) => Number(seg.dataset.fill));
}

/** The day at a given percent with the article's norm of 128, as the picture draws it. */
function at(percent: number, remaining: StationDay['remaining']): StationDay {
    return { ...DAY, percent, remaining, norm: 128 };
}

/**
 * The sentence for an article without a norm, matched on the raw text: the
 * default matcher folds the no-break space that ties «у» to the next word.
 */
const NO_NORM = (_: string, node: Element | null): boolean =>
    node?.tagName === 'SPAN' &&
    node.textContent === 'Цей виріб без норми - у\u00a0відсоток дня не входить.';

describe('StationPerson («Р-27»)', () => {
    it('draws the day percent large and what is owed in pieces under it', () => {
        render(<StationPerson view={seated(DAY)} />);

        const column = screen.getByRole('region', { name: 'Людина за столом' });
        expect(within(column).getByText('Коваленко Олег')).toBeInTheDocument();
        const hero = screen.getByTestId('station-day-hero');
        // Floor for the percent, ceiling for what is left: 68 + 32 = 100.
        const figure = within(hero).getByTestId('station-day-percent');
        expect(figure).toHaveTextContent('68 %');
        expect(figure).toHaveClass('text-st-charge');
        expect(within(hero).getByText('за день від норми')).toBeInTheDocument();
        expect(within(hero).getByText('До норми 26 шт')).toHaveClass('text-st-title');
        expect(within(hero).getByText('цього виробу · 32 %')).toBeInTheDocument();
        expect(screen.getByText('Темп 6,0 хв/шт')).toBeInTheDocument();
    });

    it('says a tempo under a minute in seconds, never as «0,3 хв/шт»', () => {
        render(<StationPerson view={seated({ ...DAY, tempo_seconds: 18 })} />);

        expect(screen.getByText('Темп 18 с/шт')).toBeInTheDocument();
    });

    it('drops the norm strip: the gauge replaces «Норма дня» and «N з M шт»', () => {
        render(<StationPerson view={seated(DAY)} />);

        expect(screen.queryByText(/Норма дня/)).not.toBeInTheDocument();
        expect(screen.queryByText(/з 82 шт/)).not.toBeInTheDocument();
    });

    it('lists the runs and marks the one in progress', () => {
        render(<StationPerson view={seated(DAY)} />);

        const runs = within(screen.getByRole('region', { name: 'Сьогодні' })).getAllByRole(
            'listitem',
        );
        expect(runs).toHaveLength(2);
        expect(runs[0]).toHaveTextContent('08:00-10:10');
        expect(runs[0]).toHaveTextContent('40,2 %');
        expect(runs[1]).toHaveTextContent('зараз');
        expect(runs[1]).toHaveAttribute('aria-current', 'true');
    });

    it('writes decimals with the Ukrainian comma', () => {
        expect(decimalUk(68.25)).toBe('68,3');
        expect(decimalUk(40)).toBe('40');
    });
});

describe('StationPerson: the day as «Заряд» («Р-27g»)', () => {
    it('34 %: three full segments and the fourth four tenths, the remainder under the figure', () => {
        render(
            <StationPerson
                view={seated(at(34.2, { count: 85, article: '8S4P', percent_left: 65.8 }))}
            />,
        );

        expect(screen.getByTestId('station-day-percent')).toHaveTextContent('34 %');
        const main = fills(screen.getByTestId('charge-main'));
        expect(main.slice(0, 3)).toEqual([1, 1, 1]);
        expect(main[3]).toBeCloseTo(0.4);
        expect(main.slice(4)).toEqual([0, 0, 0, 0, 0, 0]);
        expect(screen.queryByTestId('charge-over')).not.toBeInTheDocument();
        expect(screen.getByText('До норми 85 шт')).toBeInTheDocument();
        expect(screen.getByText('цього виробу · 66 %')).toBeInTheDocument();
    });

    it('89 %: the segment in progress fills partly, so every scan moves it', () => {
        render(
            <StationPerson
                view={seated(at(89.35, { count: 14, article: '8S4P', percent_left: 10.6 }))}
            />,
        );

        const cell = screen.getByTestId('charge-main');
        const main = fills(cell);
        expect(main.slice(0, 8)).toEqual([1, 1, 1, 1, 1, 1, 1, 1]);
        expect(main[8]).toBeCloseTo(0.9);
        expect(main[9]).toBe(0);
        // The partial segment's fill stands nine tenths of its height, in the station's orange.
        const ninth = within(cell).getAllByTestId('charge-segment').at(8)?.querySelector('i');
        expect(parseFloat(ninth?.style.height ?? '')).toBeCloseTo(90);
        expect(ninth).toHaveClass('bg-st-accent');
        expect(screen.getByTestId('station-day-percent')).toHaveClass('text-ink');
        expect(screen.getByText('До норми 14 шт')).toBeInTheDocument();
    });

    it('100 %: the cell is full in the accent and says «Норму виконано» once, no percent repeated', () => {
        render(<StationPerson view={seated(at(100, null))} />);

        const figure = screen.getByTestId('station-day-percent');
        expect(figure).toHaveTextContent('100 %');
        expect(figure).toHaveClass('text-accent-text');
        expect(fills(screen.getByTestId('charge-main'))).toEqual(Array<number>(10).fill(1));
        expect(screen.getByTestId('charge-main').querySelector('i')).toHaveClass('bg-accent');
        expect(screen.queryByTestId('charge-over')).not.toBeInTheDocument();
        expect(screen.getByText('Норму виконано')).toBeInTheDocument();
        expect(screen.queryByText(/понад норму/)).not.toBeInTheDocument();
        expect(screen.queryByText(/Норму виконано ·/)).not.toBeInTheDocument();
    });

    it('112 %: the short over-norm cell above, one full segment and two tenths, and the pieces past the norm', () => {
        render(<StationPerson view={seated(at(112.4, null))} />);

        expect(screen.getByTestId('station-day-percent')).toHaveTextContent('112 %');
        expect(fills(screen.getByTestId('charge-main'))).toEqual(Array<number>(10).fill(1));
        const over = screen.getByTestId('charge-over');
        const overFills = fills(over);
        expect(overFills).toHaveLength(3);
        expect(overFills[0]).toBe(1);
        expect(overFills[1]).toBeCloseTo(0.2);
        expect(overFills[2]).toBe(0);
        expect(over.querySelector('i')).toHaveClass('bg-success');
        expect(screen.getByText('Норму виконано')).toBeInTheDocument();
        // (112,4 − 100) / 100 × 128 = 15,87 → 15 whole pieces.
        expect(screen.getByText('+15 шт понад норму')).toBeInTheDocument();
    });

    it('an article without a norm keeps the day figure and the gauge, says why, and never «0 %»', () => {
        render(
            <StationPerson
                view={seated({
                    ...DAY,
                    percent: 81.5,
                    remaining: null,
                    norm_missing: true,
                    norm: null,
                    done: null,
                })}
            />,
        );

        expect(screen.getByTestId('station-day-percent')).toHaveTextContent('81 %');
        expect(screen.getByTestId('station-charge')).toBeInTheDocument();
        expect(screen.getByText(NO_NORM)).toBeInTheDocument();
        expect(screen.queryByText(/До норми/)).not.toBeInTheDocument();
        expect(screen.queryByText('Норму для цього виробу не задано')).not.toBeInTheDocument();
    });

    it('a norm-less stage (assembly after welding) shows the same state, not an empty line', () => {
        render(
            <StationPerson
                view={seated({
                    ...DAY,
                    percent: 47.7,
                    remaining: null,
                    norm_missing: false,
                    norm: null,
                    done: null,
                })}
            />,
        );

        expect(screen.getByTestId('station-day-percent')).toHaveTextContent('47 %');
        expect(screen.getByText(NO_NORM)).toBeInTheDocument();
    });

    it('a day with no percent draws no figure and no gauge: never «0 %»', () => {
        const { rerender } = render(
            <StationPerson
                view={seated({
                    ...DAY,
                    percent: null,
                    remaining: null,
                    norm_missing: true,
                    norm: null,
                })}
            />,
        );
        expect(screen.queryByTestId('station-day-percent')).not.toBeInTheDocument();
        expect(screen.queryByTestId('station-charge')).not.toBeInTheDocument();
        expect(screen.queryByText(/^0 %$/)).not.toBeInTheDocument();
        expect(screen.getByText(NO_NORM)).toBeInTheDocument();

        // Assembly or testing all day: no norm exists there, and the header says so.
        rerender(
            <StationPerson
                view={seated({
                    ...DAY,
                    percent: null,
                    remaining: null,
                    norm_missing: false,
                    norm: null,
                })}
            />,
        );
        expect(screen.queryByTestId('station-day-hero')).not.toBeInTheDocument();
        expect(screen.queryByText(/без норми/)).not.toBeInTheDocument();

        rerender(
            <StationPerson
                view={seated({ ...DAY, percent: null, runs: [], remaining: null, norm: null })}
            />,
        );
        expect(screen.getByText('Сьогодні ще немає сканувань')).toBeInTheDocument();
    });

    it('fills a segment by its tenth of the percent and counts the pieces past the norm', () => {
        expect(segmentFill(89, 8)).toBeCloseTo(0.9);
        expect(segmentFill(89, 9)).toBe(0);
        expect(segmentFill(100, 9)).toBe(1);
        expect(overNormPieces(at(112.4, null))).toBe(15);
        expect(overNormPieces(at(100.5, null))).toBeNull();
        expect(overNormPieces({ ...at(125, null), norm: 4 })).toBe(1);
        expect(overNormPieces({ ...at(130, null), norm: null })).toBeNull();
    });
});
