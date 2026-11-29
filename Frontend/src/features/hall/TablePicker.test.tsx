import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { productionApi, type TableWithDevices } from '@/api/production.api';
import { ToastProvider } from '@/components/ui';

import TablePicker from './TablePicker';
import { CREATE_NEEDS_RIGHT } from './tableWords';

vi.mock('@/api/production.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/production.api')>();
    return {
        ...actual,
        productionApi: {
            ...actual.productionApi,
            getTableDevices: vi.fn(),
            createWorkplace: vi.fn(),
        },
    };
});

/**
 * «Поставити на стіл…» («Я-21», plan P-161 D6): every table offered, grouped by
 * zone and saying what stands there; a refused one greyed with its sentence;
 * the search folds case, spaces, hyphens and underscores; and
 * «Створити стіл…» makes a table and puts the device on it in one press.
 */

const table = (over: Partial<TableWithDevices>): TableWithDevices => ({
    id: 1,
    code: 's1_1',
    label_uk: 'Пайка 1_1',
    station_kind: 'soldering',
    is_active: true,
    on_scheme: true,
    zone: { id: 'zone-s', label: 'Пайка' },
    held: false,
    devices: [],
    printer: null,
    refusals: { tablet: null, pc: null },
    here: { tablet: 'Планшет уже стоїть за цим столом.', pc: 'ПК уже стоїть за цим столом.' },
    ...over,
});

const TABLES = [
    table({}),
    table({ id: 2, code: 's1_3', label_uk: 'Пайка 1_3', is_active: false }),
    table({
        id: 3,
        code: 'a1_2',
        label_uk: 'Складання 1_2',
        station_kind: 'assembly',
        zone: { id: 'zone-a', label: 'Складання' },
        held: true,
        devices: [
            {
                kind: 'tablet',
                id: '9',
                name: 'Планшет 9',
                state: 'online',
                seen_at: null,
                battery: 50,
                plugged: false,
            },
        ],
        refusals: {
            tablet: 'За столом «Складання 1_2» сидить людина — спершу звільніть стіл.',
            pc: null,
        },
    }),
];

const ZONE_S = {
    id: 'zone-s',
    label: 'Пайка',
    letter: 's',
    stage: 'soldering' as const,
    suggested_code: 's1_4',
    suggested_label: 'Пайка 1_4',
};

function renderPicker(over: { canCreate?: boolean; onPut?: (code: string) => Promise<unknown> }) {
    const onPut = over.onPut ?? vi.fn(() => Promise.resolve({ status: 'success' }));
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    render(
        <QueryClientProvider client={client}>
            <ToastProvider>
                <TablePicker
                    label="Поставити на стіл…"
                    deviceKind="tablet"
                    deviceName="Планшет 3"
                    currentCode={null}
                    fallback={[]}
                    canCreate={over.canCreate ?? true}
                    onPut={onPut}
                />
            </ToastProvider>
        </QueryClientProvider>,
    );
    return onPut;
}

async function openList(user: ReturnType<typeof userEvent.setup>) {
    const field = screen.getByRole('combobox', { name: 'Поставити на стіл…' });
    await waitFor(() => expect(productionApi.getTableDevices).toHaveBeenCalled());
    await user.click(field);
    return field;
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(productionApi.getTableDevices).mockResolvedValue({
        zones: [ZONE_S],
        tables: TABLES,
    });
});

describe('TablePicker', () => {
    it('groups the tables by zone and says what stands on each', async () => {
        const user = userEvent.setup();
        renderPicker({});
        await openList(user);

        const list = await screen.findByRole('listbox', { name: 'Поставити на стіл…' });
        await within(list).findByRole('group', { name: 'Пайка' });
        const solder = within(list).getByRole('group', { name: 'Пайка' });
        expect(within(solder).getAllByRole('option')).toHaveLength(2);
        const assembly = within(list).getByRole('group', { name: 'Складання' });
        expect(within(assembly).getByRole('option')).toHaveTextContent('Планшет 9');
    });

    it('offers a table that is switched off, and the request carries it', async () => {
        const user = userEvent.setup();
        const onPut = renderPicker({});
        await openList(user);

        const off = await screen.findByRole('option', { name: /s1_3 · Пайка 1_3/ });
        expect(off).toHaveTextContent('вимкнено');
        expect(off).not.toHaveAttribute('aria-disabled');
        await user.click(off);

        expect(onPut).toHaveBeenCalledWith('s1_3');
    });

    it('greys a refused table with the server’s sentence, and a press sends nothing', async () => {
        const user = userEvent.setup();
        const onPut = renderPicker({});
        await openList(user);

        const held = await screen.findByRole('option', { name: /a1_2 · Складання 1_2/ });
        expect(held).toHaveAttribute('aria-disabled', 'true');
        expect(held).toHaveTextContent(
            'За столом «Складання 1_2» сидить людина — спершу звільніть стіл.',
        );
        await user.click(held);

        expect(onPut).not.toHaveBeenCalled();
    });

    it.each([['S1-3'], ['пайка 1 3'], ['s13'], ['ПАЙКА13']])(
        'finds s1_3 by «%s», whatever the case, spaces, hyphens or underscores',
        async (typed) => {
            const user = userEvent.setup();
            renderPicker({});
            const field = await openList(user);
            await screen.findByRole('option', { name: /s1_1 · Пайка 1_1/ });

            await user.type(field, typed);

            const options = screen
                .getAllByRole('option')
                .filter((option) => !option.textContent?.includes('Створити стіл'));
            expect(options).toHaveLength(1);
            expect(options[0]).toHaveTextContent('s1_3 · Пайка 1_3');
        },
    );

    it('creates a table and puts the device on it in one press', async () => {
        vi.mocked(productionApi.createWorkplace).mockResolvedValue({
            id: 4,
            code: 's1_4',
            station_kind: 'soldering',
            label_uk: 'Пайка 1_4',
            is_active: false,
            first_on_at: null,
            can_delete: true,
            allowed_posts: null,
            item: null,
            hall: { key: 'hall', version: 2, items: [], updated_by_name: null, updated_at: null },
            notice: null,
        });
        const user = userEvent.setup();
        const onPut = renderPicker({});
        await openList(user);

        await user.click(await screen.findByRole('option', { name: /Створити стіл…/ }));
        expect(screen.getByLabelText('Код столу')).toHaveValue('s1_4');
        await user.click(
            screen.getByRole('button', { name: 'Створити стіл і поставити сюди Планшет 3' }),
        );

        await waitFor(() =>
            expect(productionApi.createWorkplace).toHaveBeenCalledWith({
                zone_item_id: 'zone-s',
                code: 's1_4',
                label_uk: 'Пайка 1_4',
                station_kind: 'soldering',
            }),
        );
        await waitFor(() => expect(onPut).toHaveBeenCalledWith('s1_4'));
    });

    it('says the table was made when the device could not go on it', async () => {
        vi.mocked(productionApi.createWorkplace).mockResolvedValue({
            id: 4,
            code: 's1_4',
            station_kind: 'soldering',
            label_uk: 'Пайка 1_4',
            is_active: false,
            first_on_at: null,
            can_delete: true,
            allowed_posts: null,
            item: null,
            hall: { key: 'hall', version: 2, items: [], updated_by_name: null, updated_at: null },
            notice: null,
        });
        const user = userEvent.setup();
        renderPicker({ onPut: () => Promise.reject(new Error('Планшет не на зв’язку.')) });
        await openList(user);

        await user.click(await screen.findByRole('option', { name: /Створити стіл…/ }));
        await user.click(
            screen.getByRole('button', { name: 'Створити стіл і поставити сюди Планшет 3' }),
        );

        expect(
            await screen.findByText(/Стіл «Пайка 1_4» створено, але Планшет 3 не поставлено/),
        ).toBeInTheDocument();
    });

    it('keeps «Створити стіл…» inactive with its reason without manage_production', async () => {
        const user = userEvent.setup();
        renderPicker({ canCreate: false });
        await openList(user);

        const create = await screen.findByRole('option', { name: /Створити стіл…/ });
        expect(create).toHaveAttribute('aria-disabled', 'true');
        expect(create).toHaveTextContent(CREATE_NEEDS_RIGHT);
        await user.click(create);
        expect(screen.queryByLabelText('Код столу')).toBeNull();
    });

    describe('the swap («Щ-8», card «В-138»)', () => {
        const PCS = [
            table({
                id: 10,
                code: 'w1_1',
                label_uk: 'Зварка 1_1',
                zone: { id: 'zone-w', label: 'Зварка' },
                occupants: {
                    tablet: null,
                    pc: { kind: 'pc', id: 'page-own', label: '192.0.2.11' },
                },
            }),
            table({
                id: 11,
                code: 'w1_2',
                label_uk: 'Зварка 1_2',
                zone: { id: 'zone-w', label: 'Зварка' },
                occupants: {
                    tablet: null,
                    pc: { kind: 'pc', id: 'page-other', label: '192.0.2.12' },
                },
            }),
            table({
                id: 12,
                code: 'w1_3',
                label_uk: 'Зварка 1_3',
                zone: { id: 'zone-w', label: 'Зварка' },
                occupants: { tablet: null, pc: null },
            }),
        ];

        function renderSwap(currentCode: string | null) {
            const onPut = vi.fn(() => Promise.resolve({ status: 'success' }));
            const onSwap = vi.fn(() => Promise.resolve({ status: 'success' }));
            const client = new QueryClient({
                defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
            });
            render(
                <QueryClientProvider client={client}>
                    <ToastProvider>
                        <TablePicker
                            label="Перенести на стіл…"
                            deviceKind="pc"
                            deviceName="ПК station-1"
                            currentCode={currentCode}
                            fallback={[]}
                            canCreate={false}
                            onPut={onPut}
                            swap={{ ownId: 'page-own', onSwap }}
                        />
                    </ToastProvider>
                </QueryClientProvider>,
            );
            return { onPut, onSwap };
        }

        async function open(user: ReturnType<typeof userEvent.setup>) {
            const field = screen.getByRole('combobox', { name: 'Перенести на стіл…' });
            await waitFor(() => expect(productionApi.getTableDevices).toHaveBeenCalled());
            await user.click(field);
        }

        beforeEach(() => {
            vi.mocked(productionApi.getTableDevices).mockResolvedValue({
                zones: [],
                tables: PCS,
            });
        });

        it('offers one action at a table with one PC, and the press swaps both', async () => {
            const user = userEvent.setup();
            const { onPut, onSwap } = renderSwap('w1_1');
            await open(user);

            const other = await screen.findByRole('option', { name: /w1_2 · Зварка 1_2/ });
            expect(other).toHaveTextContent('Поміняти місцями з «192.0.2.12»');
            await user.click(other);

            expect(onSwap).toHaveBeenCalledWith('page-other', 'w1_2');
            expect(onPut).not.toHaveBeenCalled();
        });

        it('moves, with no action, to a table without a PC', async () => {
            const user = userEvent.setup();
            const { onPut, onSwap } = renderSwap('w1_1');
            await open(user);

            const empty = await screen.findByRole('option', { name: /w1_3 · Зварка 1_3/ });
            expect(empty).not.toHaveTextContent('Поміняти місцями');
            await user.click(empty);

            expect(onPut).toHaveBeenCalledWith('w1_3');
            expect(onSwap).not.toHaveBeenCalled();
        });

        it('offers no swap for a device that stands nowhere', async () => {
            const user = userEvent.setup();
            const { onPut, onSwap } = renderSwap(null);
            await open(user);

            const other = await screen.findByRole('option', { name: /w1_2 · Зварка 1_2/ });
            expect(other).not.toHaveTextContent('Поміняти місцями');
            await user.click(other);

            expect(onPut).toHaveBeenCalledWith('w1_2');
            expect(onSwap).not.toHaveBeenCalled();
        });
    });
});
