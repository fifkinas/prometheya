import { fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { FloorLive } from '@/api/floor.api';

const live = vi.hoisted(() => {
    const box: { current: unknown } = { current: null };
    return box;
});
const frame = vi.hoisted(() => ({ width: 0, height: 0 }));

vi.mock('./useFloorLive', () => ({
    useFloorLive: () => live.current,
}));
vi.mock('@/features/panel-overview/useFitHeight', () => ({
    useBoxSize: () => frame,
}));

import FloorHall from './FloorHall';
import FloorStock from './FloorStock';
import FloorToday from './FloorToday';
import { madeWords, TWO_LINES_MIN_SCALE } from './floorWords';

const ZONE = {
    id: 'zone-a',
    kind: 'zone' as const,
    x: 0,
    y: 0,
    w: 2000,
    h: 1200,
    z: 0,
    payload: { label: 'Пайка', color: 'sky' as const },
};
const TABLE_ITEM = {
    id: 'table-1',
    kind: 'workplace' as const,
    x: 40,
    y: 40,
    w: 80,
    h: 40,
    z: 1,
    payload: { workplace_id: 1 },
};

const DATA: FloorLive = {
    as_of: '2026-12-10T10:40:00+02:00',
    hall: {
        items: [ZONE, TABLE_ITEM],
        tables: [
            {
                id: 1,
                code: 's1_0',
                label_uk: 'Пайка 1',
                station_kind: 'soldering',
                is_active: true,
                person: 'Коваль Петро',
                article: 'PRO-ZV-1',
                made: 46,
                made_word: 'спаяно',
            },
            {
                id: 2,
                code: 's1_1',
                label_uk: 'Пайка 2',
                station_kind: 'soldering',
                is_active: true,
                person: 'приховано',
                article: null,
                made: 0,
                made_word: null,
            },
        ],
    },
    today: {
        on_shift: 2,
        people: ['Іваненко Іван', 'приховано'],
        foremen: [
            { name: 'Бригадир Андрій', state: 'submitted', word: 'здав' },
            { name: 'Бригадир Борис', state: 'open', word: 'не здав' },
        ],
        submitted: 1,
    },
    shelf: {
        materials: [
            {
                name: 'Нікель',
                unit: 'м',
                quantity: 5,
                short: [{ order_number: 'ORD-7', quantity: 15 }],
            },
            { name: 'Балансир', unit: 'шт', quantity: 44.4, short: [] },
        ],
        orders: [
            {
                order_number: 'ORD-7',
                status: 'short',
                short: [{ name: 'Нікель', unit: 'м', quantity: 15 }],
            },
        ],
    },
};

const answered = (data: FloorLive) => ({
    data,
    isPending: false,
    isError: false,
    refetch: vi.fn(),
});

beforeEach(() => {
    live.current = answered(DATA);
    frame.width = 0;
    frame.height = 0;
});

describe('the partner’s floor («ЗВ-4»)', () => {
    it('polls every thirty seconds', async () => {
        const real = await vi.importActual<typeof import('./useFloorLive')>('./useFloorLive');
        expect(real.FLOOR_POLL_MS).toBe(30_000);
    });

    it('«Сьогодні»: the foremen in three words and who is on shift by name', () => {
        render(<FloorToday />);
        expect(screen.getByText('станом на 10:40')).toBeInTheDocument();
        expect(screen.getByText('здали 1 з 2')).toBeInTheDocument();
        expect(screen.getByText('здав')).toBeInTheDocument();
        expect(screen.getByText('не здав')).toBeInTheDocument();
        const people = screen.getByRole('region', { name: 'На зміні' });
        expect(within(people).getByText('Іваненко Іван')).toBeInTheDocument();
        expect(within(people).getByText('приховано')).toBeInTheDocument();
    });

    it('«На зміні» names its source beside the count', () => {
        render(<FloorToday />);
        const people = screen.getByRole('region', { name: 'На зміні' });
        expect(within(people).getByText('2 за поданими відомостями')).toBeInTheDocument();
    });

    it('with no statement handed in, «На зміні» is a sentence and never «0»', () => {
        live.current = answered({
            ...DATA,
            today: { ...DATA.today, on_shift: 0, people: [], submitted: 0 },
        });
        render(<FloorToday />);
        const people = screen.getByRole('region', { name: 'На зміні' });
        expect(
            within(people).getByText(/Поки жоден бригадир не здав зміну/),
        ).toBeInTheDocument();
        expect(within(people).queryByText(/0/)).not.toBeInTheDocument();
        expect(within(people).queryByText(/за поданими відомостями/)).not.toBeInTheDocument();
    });

    it('«Зал»: a tile is the name and under it today’s count with the stage word', () => {
        render(<FloorHall />);
        const tiles = screen.getAllByTestId('floor-tile');
        expect(tiles).toHaveLength(2);
        expect(within(tiles[0]!).getByText('Коваль Петро')).toBeInTheDocument();
        expect(within(tiles[0]!).getByText('спаяно 46')).toBeInTheDocument();
        expect(within(tiles[0]!).getByText('PRO-ZV-1')).toBeInTheDocument();
        expect(within(tiles[1]!).getByText('приховано')).toBeInTheDocument();
        expect(madeWords({ made: 0, made_word: null })).toBeNull();
    });

    it('draws no switch while two lines fit on the plan', () => {
        render(<FloorHall />);
        expect(screen.queryByRole('group', { name: 'Що показувати на столах плану' })).toBeNull();
    });

    it('zoomed out past two lines, «Імена · Штуки» picks the one the plan keeps', () => {
        expect(TWO_LINES_MIN_SCALE).toBeLessThan(1);
        frame.width = 200;
        frame.height = 120;
        render(<FloorHall />);
        const plan = screen.getByTestId('floor-plan');
        expect(screen.getByRole('button', { name: 'Імена', pressed: true })).toBeInTheDocument();
        expect(plan.querySelector('[data-live]')).not.toBeNull();
        expect(plan.querySelector('[data-made]')).toBeNull();

        fireEvent.click(screen.getByRole('button', { name: 'Штуки' }));
        expect(plan.querySelector('[data-live]')).toBeNull();
        expect(plan.querySelector('[data-made]')).toHaveTextContent('спаяно 46');
    });

    it('«Залишки»: every material with its quantity, and «не вистачає» per order', () => {
        render(<FloorStock />);
        expect(screen.getByText('44,4 шт')).toBeInTheDocument();
        expect(screen.getByText('ORD-7: 15 м')).toBeInTheDocument();
        expect(screen.getByText('не вистачає')).toBeInTheDocument();
        expect(screen.getByText('Нікель 15 м')).toBeInTheDocument();
    });

    it('says the failure in words and offers a retry', () => {
        live.current = { data: undefined, isPending: false, isError: true, refetch: vi.fn() };
        render(<FloorStock />);
        expect(screen.getByRole('alert')).toHaveTextContent(
            'Сервер не відповів: цех не прочитано.',
        );
        expect(screen.getByRole('button', { name: 'Завантажити ще раз' })).toBeInTheDocument();
    });
});
