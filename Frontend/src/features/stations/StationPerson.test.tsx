import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import type { StationDay, StationView } from '@/api/production.api';

import { makeStationView } from './stationFixtures';
import { decimalUk } from './stationDayText';
import StationPerson from './StationPerson';

const BINDING = {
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

describe('StationPerson («Р-27»)', () => {
    it('draws the day percent large and what is owed in pieces beside it', () => {
        render(<StationPerson view={seated(DAY)} />);

        const column = screen.getByRole('region', { name: 'Людина за столом' });
        expect(within(column).getByText('Коваленко Олег')).toBeInTheDocument();
        const hero = screen.getByTestId('station-day-hero');
        // Floor for the percent, ceiling for what is left: 68 + 32 = 100.
        expect(within(hero).getByText('68 %')).toHaveClass('text-st-display');
        expect(within(hero).getByText('До норми 26 шт')).toHaveClass('text-st-title');
        expect(within(hero).getByText('цього виробу · 32 %')).toBeInTheDocument();
        expect(screen.getByText('Темп 6,0 хв/шт')).toBeInTheDocument();
    });

    it('lists the runs and marks the one in progress', () => {
        render(<StationPerson view={seated(DAY)} />);

        const runs = within(screen.getByRole('region', { name: 'Сьогодні' })).getAllByRole(
            'listitem',
        );
        expect(runs).toHaveLength(2);
        expect(runs[0]).toHaveTextContent('08:00–10:10');
        expect(runs[0]).toHaveTextContent('40,2 %');
        expect(runs[1]).toHaveTextContent('зараз');
        expect(runs[1]).toHaveAttribute('aria-current', 'true');
    });

    it('says the norm is met, missing, or that nothing is scanned yet', () => {
        const { rerender } = render(
            <StationPerson view={seated({ ...DAY, percent: 104.5, remaining: null })} />,
        );
        expect(screen.getByText('Норму виконано · 104 %')).toBeInTheDocument();

        rerender(
            <StationPerson
                view={seated({ ...DAY, percent: null, remaining: null, norm_missing: true })}
            />,
        );
        expect(screen.getByText('Норму для цього виробу не задано')).toBeInTheDocument();

        rerender(
            <StationPerson
                view={seated({ ...DAY, percent: null, runs: [], remaining: null, norm: null })}
            />,
        );
        expect(screen.getByText('Сьогодні ще немає сканувань')).toBeInTheDocument();
    });

    it('writes decimals with the Ukrainian comma', () => {
        expect(decimalUk(68.25)).toBe('68,3');
        expect(decimalUk(40)).toBe('40');
    });
});
