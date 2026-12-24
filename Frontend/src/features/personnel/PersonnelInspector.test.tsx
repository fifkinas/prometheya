import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { ReactNode } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { BoardTable, PersonnelItem } from '@/api/personnel.api';
import { productionApi, type HallItem, type WorkplaceWithBinding } from '@/api/production.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import PersonnelInspector from './PersonnelInspector';

vi.mock('@/api/production.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/production.api')>();
    return {
        ...actual,
        productionApi: {
            ...actual.productionApi,
            getWorkplaces: vi.fn(),
            getTableDevices: vi.fn(),
            getTablePrinters: vi.fn(),
            getPostOptions: vi.fn(),
            removeWorkplace: vi.fn(),
        },
    };
});

/**
 * One inspector, two modes («Я-2»): in «Схема» the hall's own sections —
 * moved from the hall's page — with the zone's «Посади за замовчуванням»
 * («Я-4»); in «Люди» the plan's, with the scheme's tables as cards.
 */

const POSTS = [
    { code: 'solderer', label_uk: 'Паяльщик' },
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

/** The row the table's card reads for table 7 («Я-20»: the card reads the table itself). */
const ROW: WorkplaceWithBinding = {
    id: 7,
    code: 's1_1',
    label_uk: 'Пайка 1_1',
    station_kind: 'soldering',
    is_active: true,
    first_on_at: '2026-11-01T06:00:00Z',
    can_delete: false,
    allowed_posts: null,
    binding: null,
    printer_id: null,
    printer_label: null,
};

function rowIs(row: WorkplaceWithBinding) {
    vi.mocked(productionApi.getWorkplaces).mockResolvedValue([row]);
    vi.mocked(productionApi.getTableDevices).mockResolvedValue({
        zones: [],
        tables: [
            {
                id: row.id,
                code: row.code,
                label_uk: row.label_uk,
                station_kind: row.station_kind,
                is_active: row.is_active,
                on_scheme: true,
                zone: null,
                held: false,
                devices: [],
                printer: null,
                refusals: { tablet: null, pc: null },
                here: { tablet: 'тут', pc: 'тут' },
            },
        ],
    });
}

beforeEach(() => {
    vi.clearAllMocks();
    rowIs(ROW);
    vi.mocked(productionApi.getPostOptions).mockResolvedValue([]);
    vi.mocked(productionApi.getTablePrinters).mockResolvedValue({
        printers: [],
        fallback_label: null,
    });
});

function wrap(children: ReactNode) {
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return (
        <MemoryRouter>
            <QueryClientProvider client={client}>
                <ToastProvider>
                    <ConfirmProvider>{children}</ConfirmProvider>
                </ToastProvider>
            </QueryClientProvider>
        </MemoryRouter>
    );
}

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

function renderScheme(item: HallItem) {
    const props = {
        mode: 'scheme' as const,
        item,
        posts: POSTS,
        onPatch: vi.fn(),
        onRemove: vi.fn(),
        onRestack: vi.fn(),
        onDone: vi.fn(),
        canDevices: false,
        onTableRemoved: vi.fn(),
    };
    render(wrap(<PersonnelInspector {...props} />));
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
    render(wrap(<PersonnelInspector {...props} />));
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

        fireEvent.click(screen.getByRole('checkbox', { name: 'Паяльщик' }));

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

    it('opens the table’s own card on a table, with no drawing-only removal', async () => {
        const props = renderScheme(hall('workplace', { workplace_id: 7 }));

        expect(await screen.findByLabelText('Назва')).toHaveValue('Пайка 1_1');
        expect(screen.getByRole('region', { name: 'Пристрої на столі' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Вимкнути стіл' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Наклейка столу' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Змінити' })).toBeInTheDocument();
        // The only removal offered is the server's (D8), never a draft edit.
        expect(screen.getAllByRole('button', { name: 'Прибрати зі схеми' })).toHaveLength(1);
        expect(props.onRemove).not.toHaveBeenCalled();
    });

    it('takes a table off the scheme on the server and hands the answer back', async () => {
        const hallDoc = {
            key: 'hall',
            version: 9,
            items: [],
            updated_by_name: null,
            updated_at: null,
        };
        vi.mocked(productionApi.removeWorkplace).mockResolvedValue({
            deleted: false,
            hall: hallDoc,
        });
        const props = renderScheme(hall('workplace', { workplace_id: 7 }));

        fireEvent.click(await screen.findByRole('button', { name: 'Прибрати зі схеми' }));
        const question = await screen.findByRole('dialog', { name: /Прибрати стіл «Пайка 1_1»/ });
        fireEvent.click(within(question).getByRole('button', { name: 'Прибрати зі схеми' }));

        await waitFor(() =>
            expect(props.onTableRemoved).toHaveBeenCalledWith('workplace-1', {
                deleted: false,
                hall: hallDoc,
            }),
        );
        expect(props.onRemove).not.toHaveBeenCalled();
    });
});

describe('PersonnelInspector in «Люди»', () => {
    it('clears a table on the scheme instead of taking it off the plan', async () => {
        const props = renderBoard(card({ workplace_id: 7 }), { pinned: true });

        expect(await screen.findByText('Хто може сісти')).toBeInTheDocument();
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
        expect(screen.getByText(/Цього столу ще немає в книзі залу/)).toBeInTheDocument();
    });

    it('says who sits at the table now, from the table itself', async () => {
        rowIs({
            ...ROW,
            binding: {
                seat_id: 1003,
                worker_id: 3,
                full_name: 'Сидоренко Ольга',
                post_label: 'Паяльщик',
                photo_version: null,
                bound_at: '2026-10-17T06:05:00+03:00',
            },
        });
        renderBoard(card({ workplace_id: 7 }), { pinned: true });

        expect(
            await screen.findByText(/Зараз за столом: Сидоренко Ольга, з 06:05/),
        ).toBeInTheDocument();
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

    it('turns a table a quarter: width and height swap', async () => {
        const table = { ...hall('workplace', { workplace_id: 7 }), w: 80, h: 40 };
        const props = renderScheme(table);

        fireEvent.click(await screen.findByRole('button', { name: 'Повернути стіл' }));

        expect(props.onPatch).toHaveBeenCalledWith(expect.objectContaining({ w: 40, h: 80 }));
    });
});

/** «Я» review, low b: «Будь-хто» on a card over a zone that names posts. */
describe('PersonnelInspector and a zone’s posts on the card', () => {
    const zone = { label: 'Пайка', posts: ['solderer'] };

    it('reads an empty card in a posted zone as «за зоною», and stores «Будь-хто» when chosen', async () => {
        const props = renderBoard(card({ workplace_id: 7 }), { zone });

        expect(
            await screen.findByRole('radio', { name: 'За зоною «Пайка»: solderer' }),
        ).toBeChecked();
        fireEvent.click(screen.getByRole('radio', { name: 'Будь-хто (замість зони)' }));

        expect(props.onPatch).toHaveBeenCalledWith(
            expect.objectContaining({
                payload: expect.objectContaining({ open_to_all: true, people: [], posts: [] }),
            }),
        );
    });

    it('drops «Будь-хто» when the card goes back to the zone', async () => {
        const props = renderBoard(card({ workplace_id: 7, open_to_all: true }), { zone });

        expect(await screen.findByRole('radio', { name: 'Будь-хто (замість зони)' })).toBeChecked();
        fireEvent.click(screen.getByRole('radio', { name: 'За зоною «Пайка»: solderer' }));

        const patched = vi.mocked(props.onPatch).mock.calls[0]?.[0] as PersonnelItem;
        expect(patched.payload.open_to_all).toBeUndefined();
    });

    it('offers the three choices it always had outside a posted zone', async () => {
        renderBoard(card({ workplace_id: 7 }));

        expect(await screen.findByRole('radio', { name: 'Будь-хто' })).toBeChecked();
        expect(screen.queryByRole('radio', { name: /За зоною/ })).not.toBeInTheDocument();
    });
});
