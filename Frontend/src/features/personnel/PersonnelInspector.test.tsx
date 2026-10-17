import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import type { BoardTable, PersonnelItem } from '@/api/personnel.api';
import type { HallItem } from '@/api/production.api';
import PersonnelInspector from './PersonnelInspector';

/**
 * One inspector, two modes («Я-2»): in «Схема» the hall's own sections —
 * moved from the hall's page — with the zone's «Посади за замовчуванням»
 * («Я-4»); in «Люди» the plan's, with the scheme's tables as cards.
 */

const POSTS = [
    { code: 'solderer', label_uk: 'Паяльник' },
    { code: 'welder', label_uk: 'Зварник' },
];

const TABLE: BoardTable = {
    id: 7,
    code: 's1_1',
    label_uk: 'Пайка 1_1',
    station_kind: 'soldering',
    is_active: true,
    hall: { x: 0, y: 0, w: 40, h: 40 },
};

const hall = (kind: HallItem['kind'], payload: HallItem['payload']): HallItem => ({
    id: `${kind}-1`,
    kind,
    x: 0,
    y: 0,
    w: 320,
    h: 160,
    z: 0,
    payload,
});

function renderScheme(item: HallItem, over: { table?: BoardTable } = {}) {
    const props = {
        mode: 'scheme' as const,
        item,
        table: over.table,
        posts: POSTS,
        onPatch: vi.fn(),
        onRemove: vi.fn(),
        onRestack: vi.fn(),
        onDone: vi.fn(),
        onCreateTable: vi.fn(),
        creating: false,
        onToggleActive: vi.fn(),
        toggling: false,
    };
    render(<PersonnelInspector {...props} />);
    return props;
}

const card = (payload: PersonnelItem['payload']): PersonnelItem => ({
    id: 'table-7',
    kind: 'workplace',
    x: 0,
    y: 0,
    w: 40,
    h: 40,
    z: -1,
    payload: { people: [], posts: [], note: null, ...payload },
});

function renderBoard(item: PersonnelItem, extra: Record<string, unknown> = {}) {
    const props = {
        item,
        member: undefined,
        rosterLoaded: true,
        postLabel: (code: string) => code,
        onPatch: vi.fn(),
        onRemove: vi.fn(),
        onRestack: vi.fn(),
        onDone: vi.fn(),
        tables: { tables: [TABLE], posts: POSTS },
        roster: [],
        ...extra,
    };
    render(
        <MemoryRouter>
            <PersonnelInspector {...props} />
        </MemoryRouter>,
    );
    return props;
}

describe('PersonnelInspector in «Схема»', () => {
    it('edits a zone: its name, its letter and its default posts from the post picker', () => {
        const zone = hall('zone', { label: 'Пайка', letter: 's', posts: ['welder'] });
        const props = renderScheme(zone);

        expect(screen.getByText('Зона')).toBeInTheDocument();
        expect(screen.getByLabelText('Літера зони')).toHaveValue('s');
        expect(screen.getByText('Посади за замовчуванням')).toBeInTheDocument();
        expect(screen.getByRole('checkbox', { name: 'Зварник' })).toBeChecked();

        fireEvent.click(screen.getByRole('checkbox', { name: 'Паяльник' }));

        expect(props.onPatch).toHaveBeenCalledWith({
            ...zone,
            payload: { ...zone.payload, posts: ['welder', 'solderer'] },
        });
    });

    it('offers «Створити стіл» on a table still on paper', () => {
        const stub = hall('workplace', {
            planned_code: 'p1_1',
            label_uk: 'Упаковка 1_1',
            station_kind: null,
        });
        const props = renderScheme(stub);

        expect(screen.getByLabelText('Код стола')).toHaveValue('p1_1');
        fireEvent.click(screen.getByRole('button', { name: 'Створити стіл' }));
        expect(props.onCreateTable).toHaveBeenCalledWith(stub);
        expect(screen.getByRole('button', { name: /Прибрати зі схеми/ })).toBeInTheDocument();
    });

    it('acts on the row of a table that stands in the hall', () => {
        const props = renderScheme(hall('workplace', { workplace_id: 7 }), { table: TABLE });

        expect(screen.getByText('Пайка 1_1')).toBeInTheDocument();
        fireEvent.click(screen.getByRole('button', { name: 'Вимкнути стіл' }));
        expect(props.onToggleActive).toHaveBeenCalledWith(TABLE);
        expect(screen.queryByText('Хто може сісти')).not.toBeInTheDocument();
    });
});

describe('PersonnelInspector in «Люди»', () => {
    it('clears a table on the scheme instead of taking it off the plan', () => {
        const props = renderBoard(card({ workplace_id: 7 }), { pinned: true });

        expect(screen.getByText('Хто може сісти')).toBeInTheDocument();
        expect(screen.queryByText('Посади за замовчуванням')).not.toBeInTheDocument();
        fireEvent.click(screen.getByRole('button', { name: 'Очистити стіл' }));
        expect(props.onRemove).toHaveBeenCalledWith('table-7');
    });

    it('names a table on paper by its code and says it is not in the hall book yet', () => {
        renderBoard(card({ planned_code: 'p1_1' }), {
            pinned: true,
            stub: hall('workplace', { planned_code: 'p1_1', label_uk: 'Упаковка 1_1' }),
        });

        expect(screen.getByText('Упаковка 1_1')).toBeInTheDocument();
        expect(screen.getByText('p1_1')).toBeInTheDocument();
        expect(screen.getByText(/Цього стола ще немає в книзі залу/)).toBeInTheDocument();
    });

    it('says who sits at the table now on today’s plan', () => {
        renderBoard(card({ workplace_id: 7 }), {
            pinned: true,
            live: { full_name: 'Сидоренко Ольга', since: '2026-10-17T06:05:00+03:00' },
        });

        expect(screen.getByText(/Зараз за столом: Сидоренко Ольга, з 06:05/)).toBeInTheDocument();
    });
});
