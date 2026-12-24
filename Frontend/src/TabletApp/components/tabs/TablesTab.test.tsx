import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { productionApi, type WorkplaceWithBinding } from '@/api/production.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';
import TablesTab from './TablesTab';

/**
 * The foreman's «Столи» tab («О-4»).
 *
 * The same restriction the panel writes, from the aisle. What is under test
 * here is what the phone adds to the shared module: which tables it lists,
 * what a row says about them, and that the confirm before shutting somebody
 * out is asked on this screen too — the wording itself lives in tableAccess
 * and is pinned by the panel's own file.
 */

vi.mock('@/api/production.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/production.api')>();
    return {
        ...actual,
        productionApi: {
            ...actual.productionApi,
            getWorkplaces: vi.fn(),
            getPostOptions: vi.fn(),
            updateWorkplace: vi.fn(),
            getSeatable: vi.fn(),
            seat: vi.fn(),
            releaseTable: vi.fn(),
        },
    };
});

const WELDING: WorkplaceWithBinding = {
    id: 1,
    code: 'weld_1',
    station_kind: 'welding',
    label_uk: 'Зварювання 1',
    is_active: true,
    first_on_at: null,
    can_delete: false,
    allowed_posts: null,
    binding: {
        seat_id: 1004,
        worker_id: 4,
        full_name: 'Коваль Марія',
        post_label: 'Зварник',
        photo_version: null,
        bound_at: '2026-09-11T05:02:00Z',
    },
    printer_id: null,
    printer_label: null,
};

const SOLDERING: WorkplaceWithBinding = {
    id: 2,
    code: 'sold_1',
    station_kind: 'soldering',
    label_uk: 'Паяння 1',
    is_active: true,
    first_on_at: null,
    can_delete: false,
    allowed_posts: null,
    binding: null,
    printer_id: null,
    printer_label: null,
};

const SWITCHED_OFF: WorkplaceWithBinding = {
    ...SOLDERING,
    id: 3,
    code: 'sold_2',
    label_uk: 'Паяння 2',
    is_active: false,
};

function renderTab() {
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={client}>
            <ToastProvider>
                <ConfirmProvider>
                    <TablesTab />
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>,
    );
}

/** Open «Хто працює» on a row, by the table's own name. */
async function openAccess(label: string) {
    const row = (await screen.findByText(label)).closest('li');
    await userEvent.click(within(row as HTMLElement).getByRole('button', { name: 'Хто працює' }));
    return screen.findByRole('dialog', { name: /Хто працює за столом/ });
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(productionApi.getWorkplaces).mockResolvedValue([WELDING, SOLDERING, SWITCHED_OFF]);
    vi.mocked(productionApi.getPostOptions).mockResolvedValue([
        { code: 'welder', label_uk: 'Зварник', is_trainee: false, trade: 'welder' },
        { code: 'solderer', label_uk: 'Паяльщик', is_trainee: false, trade: 'solderer' },
        {
            code: 'connector_solderer',
            label_uk: 'Паяльщик конекторів',
            is_trainee: false,
            trade: 'solderer',
        },
        { code: 'packer', label_uk: 'Пакувальник', is_trainee: false, trade: null },
    ]);
});

describe('TablesTab', () => {
    it('lists the switched-on tables and leaves the switched-off one out', async () => {
        renderTab();

        expect(await screen.findByText('Зварювання 1')).toBeInTheDocument();
        expect(screen.getByText('weld_1 · Зварювання')).toBeInTheDocument();
        expect(screen.getByText('Паяння 1')).toBeInTheDocument();
        // A switched-off table refuses every scan already, so its restriction
        // answers no question at the bench.
        expect(screen.queryByText('Паяння 2')).not.toBeInTheDocument();
    });

    it('says a table nobody narrowed is open to everyone, and names who is at it', async () => {
        renderTab();

        const row = (await screen.findByText('Зварювання 1')).closest('li') as HTMLElement;
        expect(within(row).getByText('Будь-хто')).toBeInTheDocument();
        expect(
            within(row).getByText('Зараз за столом: Коваль Марія (Зварник)'),
        ).toBeInTheDocument();
    });

    it('shows a narrowed table in the words of the dictionary', async () => {
        vi.mocked(productionApi.getWorkplaces).mockResolvedValue([
            { ...SOLDERING, allowed_posts: ['solderer', 'connector_solderer'] },
        ]);
        renderTab();

        const row = (await screen.findByText('Паяння 1')).closest('li') as HTMLElement;
        expect(within(row).getByText('Паяльщик')).toBeInTheDocument();
        expect(within(row).getByText('Паяльщик конекторів')).toBeInTheDocument();
        expect(within(row).queryByText('Будь-хто')).not.toBeInTheDocument();
    });

    it('narrows a free table and says afterwards what it admits', async () => {
        vi.mocked(productionApi.updateWorkplace).mockResolvedValue({
            id: 2,
            code: 'sold_1',
            station_kind: 'soldering',
            label_uk: 'Паяння 1',
            is_active: true,
            first_on_at: null,
            can_delete: false,
            allowed_posts: ['solderer', 'connector_solderer'],
        });
        renderTab();

        const dialog = await openAccess('Паяння 1');
        await userEvent.click(within(dialog).getByRole('button', { name: 'Паяльщики' }));
        await userEvent.click(within(dialog).getByRole('button', { name: 'Зберегти' }));

        await waitFor(() =>
            expect(productionApi.updateWorkplace).toHaveBeenCalledWith(2, {
                allowed_posts: ['solderer', 'connector_solderer'],
            }),
        );
        expect(
            await screen.findByText(
                'За столом «Паяння 1» працюють: Паяльщик, Паяльщик конекторів.',
            ),
        ).toBeInTheDocument();
    });

    it('asks before shutting out the person standing at the table', async () => {
        renderTab();

        const dialog = await openAccess('Зварювання 1');
        await userEvent.click(within(dialog).getByRole('button', { name: 'Паяльщики' }));
        await userEvent.click(within(dialog).getByRole('button', { name: 'Зберегти' }));

        const question = await screen.findByRole('dialog', { name: /Звузити доступ до столу/ });
        expect(question).toHaveTextContent('За столом зараз Коваль Марія (Зварник)');
        expect(productionApi.updateWorkplace).not.toHaveBeenCalled();

        await userEvent.click(within(question).getByRole('button', { name: 'Звузити доступ' }));
        await waitFor(() =>
            expect(productionApi.updateWorkplace).toHaveBeenCalledWith(1, {
                allowed_posts: ['solderer', 'connector_solderer'],
            }),
        );
    });

    it('names the cause when the write is refused, and keeps the dialog open', async () => {
        vi.mocked(productionApi.updateWorkplace).mockRejectedValue(
            new ApiError(409, { detail: 'Стіл «Паяння 1» вимкнено — доступ не змінюється.' }),
        );
        renderTab();

        const dialog = await openAccess('Паяння 1');
        await userEvent.click(within(dialog).getByRole('button', { name: 'Зварники' }));
        await userEvent.click(within(dialog).getByRole('button', { name: 'Зберегти' }));

        expect(
            await screen.findByText('Стіл «Паяння 1» вимкнено — доступ не змінюється.'),
        ).toBeInTheDocument();
        expect(screen.getByRole('dialog', { name: /Хто працює за столом/ })).toBeInTheDocument();
    });

    it('says the tables did not load, and offers to try again', async () => {
        vi.mocked(productionApi.getWorkplaces).mockRejectedValue(
            new ApiError(503, { detail: 'Сервер тимчасово не відповідає. Спробуйте ще раз.' }),
        );
        renderTab();

        expect(await screen.findByText('Столи не завантажилися')).toBeInTheDocument();
        expect(
            screen.getByText('Сервер тимчасово не відповідає. Спробуйте ще раз.'),
        ).toBeInTheDocument();

        vi.mocked(productionApi.getWorkplaces).mockResolvedValue([SOLDERING]);
        await userEvent.click(screen.getByRole('button', { name: 'Спробувати ще раз' }));

        expect(await screen.findByText('Паяння 1')).toBeInTheDocument();
    });

    it('says where tables are switched on when none of them is', async () => {
        vi.mocked(productionApi.getWorkplaces).mockResolvedValue([SWITCHED_OFF]);
        renderTab();

        expect(await screen.findByText('Увімкнених столів немає')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Хто працює' })).not.toBeInTheDocument();
    });
});

describe('TablesTab, seating from the aisle («Р-18»)', () => {
    it('seats a person at a free table from the phone', async () => {
        vi.mocked(productionApi.getWorkplaces).mockResolvedValue([SOLDERING]);
        vi.mocked(productionApi.getPostOptions).mockResolvedValue([]);
        vi.mocked(productionApi.getSeatable).mockResolvedValue([
            {
                worker_id: 8,
                full_name: 'Гнатюк Олена',
                unique_code: '044',
                post_label: 'Паяльщик',
                workplace_code: null,
            },
        ]);
        vi.mocked(productionApi.seat).mockResolvedValue({
            result: 'bound',
            binding: null,
            workplace: SOLDERING,
            occupant: null,
            moved_from: null,
        });
        renderTab();

        const row = (await screen.findByText('Паяння 1')).closest('li') as HTMLElement;
        expect(within(row).getByText('Зараз за столом нікого.')).toBeInTheDocument();
        // Nobody to release at an empty table.
        expect(within(row).queryByRole('button', { name: 'Звільнити' })).not.toBeInTheDocument();

        await userEvent.click(within(row).getByRole('button', { name: 'Посадити' }));
        const dialog = await screen.findByRole('dialog', { name: 'Посадити за стіл «Паяння 1»' });
        await userEvent.click(await within(dialog).findByText('Гнатюк Олена'));

        await waitFor(() =>
            expect(productionApi.seat).toHaveBeenCalledWith('sold_1', 8, undefined, undefined),
        );
        expect(await screen.findByText('Гнатюк Олена за столом «Паяння 1».')).toBeInTheDocument();
    });

    it('keeps a masked person’s table and offers to release it («Ж-15c»)', async () => {
        vi.mocked(productionApi.getWorkplaces).mockResolvedValue([
            {
                ...WELDING,
                binding: {
                    seat_id: 2001,
                    worker_id: null,
                    full_name: 'приховано',
                    post_label: null,
                    photo_version: null,
                    bound_at: '2026-09-11T05:02:00Z',
                },
            },
        ]);
        vi.mocked(productionApi.getPostOptions).mockResolvedValue([]);
        renderTab();

        const row = (await screen.findByText('Зварювання 1')).closest('li') as HTMLElement;
        expect(within(row).getByText('Зараз за столом: приховано')).toBeInTheDocument();
        expect(within(row).getByRole('button', { name: 'Звільнити' })).toBeInTheDocument();
    });

    it('releases the person at a table after asking', async () => {
        vi.mocked(productionApi.getWorkplaces).mockResolvedValue([WELDING]);
        vi.mocked(productionApi.getPostOptions).mockResolvedValue([]);
        vi.mocked(productionApi.releaseTable).mockResolvedValue({
            released: true,
            workplace: null,
        });
        renderTab();

        const row = (await screen.findByText('Зварювання 1')).closest('li') as HTMLElement;
        await userEvent.click(within(row).getByRole('button', { name: 'Звільнити' }));
        const question = await screen.findByRole('dialog', {
            name: 'Звільнити стіл «Зварювання 1»?',
        });
        await userEvent.click(within(question).getByRole('button', { name: 'Звільнити стіл' }));

        await waitFor(() => expect(productionApi.releaseTable).toHaveBeenCalledWith('weld_1'));
    });
});
