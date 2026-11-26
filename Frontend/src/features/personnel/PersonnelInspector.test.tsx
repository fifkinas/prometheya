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
        onToggleActive: vi.fn(),
        toggling: false,
        onSticker: vi.fn(),
        stickering: false,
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

    it('has no «Створити стіл» any more: a table on paper from an old page is named for removal', () => {
        const stub = hall('workplace', {
            planned_code: 'p1_1',
            label_uk: 'Упаковка 1_1',
            station_kind: null,
        });
        renderScheme(stub);

        expect(screen.queryByRole('button', { name: 'Створити стіл' })).not.toBeInTheDocument();
        expect(screen.getByRole('alert')).toHaveTextContent(/Заготовок більше немає/);
    });

    it('prints the sticker of a table that is on, and switches an off one on first', () => {
        const props = renderScheme(hall('workplace', { workplace_id: 7 }), { table: TABLE });
        fireEvent.click(screen.getByRole('button', { name: 'Наклейка стола' }));
        expect(props.onSticker).toHaveBeenCalledWith(TABLE);
    });

    it('names the switch on the sticker button of a table that is off', () => {
        renderScheme(hall('workplace', { workplace_id: 7 }), {
            table: { ...TABLE, is_active: false },
        });
        expect(
            screen.getByRole('button', { name: 'Увімкнути й надрукувати наклейку' }),
        ).toBeInTheDocument();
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

/** «Я-3»: the floor plan's sections — material, thickness, swing, tint, equipment, the turn. */
describe('PersonnelInspector and the floor plan', () => {
    it('sets a wall’s material and thickness', () => {
        const props = renderScheme(hall('wall', { label: null }));

        expect(screen.getByLabelText('Матеріал')).toHaveValue('concrete');
        fireEvent.change(screen.getByLabelText('Матеріал'), { target: { value: 'brick' } });
        expect(props.onPatch).toHaveBeenLastCalledWith(
            expect.objectContaining({ payload: expect.objectContaining({ material: 'brick' }) }),
        );
        fireEvent.change(screen.getByLabelText('Товщина'), { target: { value: 'thin' } });
        expect(props.onPatch).toHaveBeenLastCalledWith(
            expect.objectContaining({ payload: expect.objectContaining({ thickness: 'thin' }) }),
        );
    });

    it('turns a door’s leaf to the other side', () => {
        const props = renderScheme(hall('door', { label: null, swing: 'left' }));

        fireEvent.change(screen.getByLabelText('Куди відчиняються'), {
            target: { value: 'right' },
        });

        expect(props.onPatch).toHaveBeenCalledWith(
            expect.objectContaining({ payload: expect.objectContaining({ swing: 'right' }) }),
        );
    });

    it('paints a zone with one of eight named tints, and no free picker', () => {
        const props = renderScheme(hall('zone', { label: 'Пайка', letter: 's', posts: [] }));

        const swatches = screen
            .getAllByRole('button')
            .filter((button) => button.hasAttribute('aria-pressed'));
        expect(swatches.map((button) => button.textContent)).toEqual([
            'Бурштин',
            'Блакить',
            'Зелень',
            'Пісок',
            'Лаванда',
            'Графіт',
            'Корал',
            "М'ята",
        ]);
        expect(screen.getByRole('button', { name: 'Графіт' })).toHaveAttribute(
            'aria-pressed',
            'true',
        );
        expect(document.querySelector('input[type="color"]')).toBeNull();
        fireEvent.click(screen.getByRole('button', { name: 'Бурштин' }));
        expect(props.onPatch).toHaveBeenCalledWith(
            expect.objectContaining({ payload: expect.objectContaining({ color: 'amber' }) }),
        );
    });

    it('names what a piece of equipment is', () => {
        const props = renderScheme(hall('fixture', { kind: 'other', label: '?' }));

        expect(screen.getByText('Обладнання')).toBeInTheDocument();
        fireEvent.change(screen.getByLabelText('Що це'), { target: { value: 'tunnel' } });

        expect(props.onPatch).toHaveBeenCalledWith(
            expect.objectContaining({ payload: expect.objectContaining({ kind: 'tunnel' }) }),
        );
    });

    it('turns a table a quarter: width and height swap', () => {
        const table = { ...hall('workplace', { workplace_id: 7 }), w: 80, h: 40 };
        const props = renderScheme(table, { table: TABLE });

        fireEvent.click(screen.getByRole('button', { name: 'Повернути стіл' }));

        expect(props.onPatch).toHaveBeenCalledWith(expect.objectContaining({ w: 40, h: 80 }));
    });
});

/** «Я» review, low b: «Будь-хто» on a card over a zone that names posts. */
describe('PersonnelInspector and a zone’s posts on the card', () => {
    const zone = { label: 'Пайка', posts: ['solderer'] };

    it('reads an empty card in a posted zone as «за зоною», and stores «Будь-хто» when chosen', () => {
        const props = renderBoard(card({ workplace_id: 7 }), { zone });

        expect(screen.getByRole('radio', { name: 'За зоною «Пайка»: solderer' })).toBeChecked();
        fireEvent.click(screen.getByRole('radio', { name: 'Будь-хто (замість зони)' }));

        expect(props.onPatch).toHaveBeenCalledWith(
            expect.objectContaining({
                payload: expect.objectContaining({ open_to_all: true, people: [], posts: [] }),
            }),
        );
    });

    it('drops «Будь-хто» when the card goes back to the zone', () => {
        const props = renderBoard(card({ workplace_id: 7, open_to_all: true }), { zone });

        expect(screen.getByRole('radio', { name: 'Будь-хто (замість зони)' })).toBeChecked();
        fireEvent.click(screen.getByRole('radio', { name: 'За зоною «Пайка»: solderer' }));

        const patched = vi.mocked(props.onPatch).mock.calls[0]?.[0] as PersonnelItem;
        expect(patched.payload.open_to_all).toBeUndefined();
    });

    it('offers the three choices it always had outside a posted zone', () => {
        renderBoard(card({ workplace_id: 7 }));

        expect(screen.getByRole('radio', { name: 'Будь-хто' })).toBeChecked();
        expect(screen.queryByRole('radio', { name: /За зоною/ })).not.toBeInTheDocument();
    });
});
