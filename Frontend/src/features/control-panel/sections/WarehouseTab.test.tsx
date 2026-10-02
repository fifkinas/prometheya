import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import WarehouseTab from './WarehouseTab';
import { adminApi, type StaffMember } from '@/api/admin.api';
import { directorApi, type Material } from '@/api/director.api';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

// `selectForemen` is the subject, so it is kept: only the request is faked.
vi.mock('@/api/admin.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/admin.api')>();
    return { ...actual, adminApi: { ...actual.adminApi, getStaff: vi.fn() } };
});

vi.mock('@/api/director.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/director.api')>();
    return {
        ...actual,
        directorApi: {
            ...actual.directorApi,
            addTransaction: vi.fn(),
            getArrivalOrders: vi.fn(),
            // «У-7»'s card sits on the tab; its two reads answer «off, nothing yet».
            getWarehouseSettings: vi.fn().mockResolvedValue({ auto_spend_by_scan: false }),
            getScanWriteOffs: vi.fn().mockResolvedValue([]),
        },
    };
});

// The material editor pulls in the media panel and the kinds dictionary, and
// neither says anything about who receives material.
vi.mock('@/TabletApp/components/modals/WarehouseMaterialModal', () => ({ default: () => null }));

const NICKEL: Material = {
    id: 3,
    name: 'Нікелева стрічка 0,2×10',
    current_stock: 120,
    unit: 'м',
    kind: null,
};

function staffMember(overrides: Partial<StaffMember> = {}): StaffMember {
    return {
        id: 1,
        unique_code: '001',
        full_name: 'Петренко Іван',
        specialization: 'solderer',
        system_role: 'worker',
        is_hidden: false,
        today_total: 0,
        today_output: 0,
        ...overrides,
    };
}

function renderTab(roster: StaffMember[]) {
    vi.mocked(adminApi.getStaff).mockResolvedValue(roster);
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <MemoryRouter>
            <QueryClientProvider client={queryClient}>
                <ToastProvider>
                    <ConfirmProvider>{children}</ConfirmProvider>
                </ToastProvider>
            </QueryClientProvider>
        </MemoryRouter>
    );
    return render(
        <WarehouseTab
            materials={[NICKEL]}
            specs={[]}
            loadData={vi.fn()}
            permissions={['manage_warehouse']}
        />,
        { wrapper },
    );
}

/** Opens «Видача зі складу» and reads the issue-to names out of the dropdown. */
async function issueToOptions(): Promise<string[]> {
    await userEvent.click(screen.getByRole('button', { name: /Видача/ }));
    const select = await screen.findByLabelText(/Кому видаємо/);
    return Array.from(select.querySelectorAll('option')).map((o) => o.textContent ?? '');
}

beforeEach(() => {
    vi.clearAllMocks();
});

/**
 * Who may be handed material («Л-2d», fix 7ii).
 *
 * This list used to be built from the single role code `sub_admin`, which is
 * blind to the post bundle a senior actually wears — and the day the plant's
 * one foreman moves onto hers the list would have emptied. The server answers
 * the question now, on the bundle's own rights, so a panel right ticked onto
 * one person by hand neither adds a name here nor takes one away.
 */
describe('WarehouseTab issue-to list', () => {
    it('offers whoever the server says runs a brigade', async () => {
        renderTab([
            staffMember({ id: 1, full_name: 'Петренко Іван', runs_a_brigade: false }),
            staffMember({
                id: 2,
                full_name: 'Шпак Жанна',
                system_role: 'sub_admin',
                runs_a_brigade: true,
            }),
            staffMember({
                id: 5,
                full_name: 'Коваль Степан',
                system_role: 'post_10',
                runs_a_brigade: true,
            }),
            staffMember({
                id: 3,
                full_name: 'Сайкевич Галина',
                system_role: 'hr',
                runs_a_brigade: false,
            }),
        ]);

        const options = await issueToOptions();

        expect(options).toContain('Шпак Жанна');
        // A senior on his post's own bundle — the shape no list of role codes
        // could name, and the one that receives solder and strip for his trade.
        expect(options).toContain('Коваль Степан');
        expect(options).not.toContain('Петренко Іван');
        expect(options).not.toContain('Сайкевич Галина');
    });

    it('still offers issuing without confirmation when nobody runs a brigade', async () => {
        // An older server sends no flag at all. A short list is honest; a name
        // the server would then refuse is not.
        renderTab([staffMember({ id: 2, system_role: 'sub_admin' })]);

        expect(await issueToOptions()).toEqual(['Не обрано (Без підтвердження)']);
    });
});

/**
 * «До замовлення» on a receipt («У-6», 02.10.2026): the orders short of this
 * very material first, with how much; the pick rides the receipt as its
 * `order_id`; an issue never offers it.
 */
describe('WarehouseTab receipt to an order', () => {
    beforeEach(() => {
        vi.mocked(directorApi.getArrivalOrders).mockResolvedValue([
            { id: 11, customer: 'ТОВ «Дніпро-Енерго»', due_date: '2026-10-10', short: {} },
            {
                id: 12,
                customer: 'ТОВ «Дніпро-Енерго»',
                due_date: '2026-10-20',
                short: { '3': 44.4 },
            },
        ]);
        vi.mocked(directorApi.addTransaction).mockResolvedValue({});
    });

    it('lists the short order first and books the receipt to the one picked', async () => {
        const user = userEvent.setup();
        renderTab([]);
        await user.click(screen.getByRole('button', { name: /Прийом/ }));

        const select = await screen.findByLabelText(/До замовлення/);
        expect(Array.from(select.querySelectorAll('option')).map((o) => o.textContent)).toEqual([
            'Без замовлення',
            '№ 12 · ТОВ «Дніпро-Енерго» — не вистачає 44,4 м',
            '№ 11 · ТОВ «Дніпро-Енерго»',
        ]);
        await user.selectOptions(select, '12');
        await user.type(screen.getByLabelText('Кількість'), '50');
        await user.click(screen.getByRole('button', { name: 'Підтвердити' }));

        await waitFor(() =>
            expect(directorApi.addTransaction).toHaveBeenCalledWith(
                3,
                50,
                'IN',
                'Прихід від постачальника',
                undefined,
                12,
            ),
        );
    });

    it('an issue offers no order and sends none', async () => {
        const user = userEvent.setup();
        renderTab([]);
        await user.click(screen.getByRole('button', { name: /Видача/ }));
        await screen.findByLabelText(/Кому видаємо/);
        expect(screen.queryByLabelText(/До замовлення/)).not.toBeInTheDocument();
        expect(directorApi.getArrivalOrders).not.toHaveBeenCalled();
    });
});
