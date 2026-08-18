import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ToastProvider } from '@/components/ui';
import SpecializationsPanel from './SpecializationsPanel';
import { staffApi } from '@/api/staff.api';

vi.mock('@/api/staff.api', () => ({
    staffApi: {
        getSpecializationDictionary: vi.fn(),
        createSpecialization: vi.fn(),
        setSpecializationRetired: vi.fn(),
        setSpecializationHighRate: vi.fn(),
        reorderSpecializations: vi.fn(),
        getSystemRoles: vi.fn(),
    },
}));

function renderPanel() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>{children}</ToastProvider>
        </QueryClientProvider>
    );
    return render(<SpecializationsPanel />, { wrapper });
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(staffApi.getSpecializationDictionary).mockResolvedValue([
        {
            id: 1,
            value: 'solderer',
            label: 'Паяльщик',
            is_retired: false,
            is_high_rate: true,
            display_order: 1,
            holders: 7,
        },
        {
            id: 2,
            value: 'мотальник',
            label: 'мотальник',
            is_retired: true,
            is_high_rate: false,
            display_order: 2,
            holders: 0,
        },
    ]);
    // Deliberately handed over out of order, and with the two top roles sharing
    // a rank: sorting by rank alone would leave that pair to the array's own
    // order, which is the defect display_order was added to settle.
    vi.mocked(staffApi.getSystemRoles).mockResolvedValue([
        {
            role: 'worker',
            rank: 0,
            display_order: 70,
            permissions: [{ code: 'print_labels', label: 'Друкує етикетки' }],
        },
        {
            role: 'super_admin',
            rank: 6,
            display_order: 20,
            permissions: [{ code: 'manage_system', label: 'Керує системою' }],
        },
        {
            role: 'director',
            rank: 6,
            display_order: 10,
            permissions: [{ code: 'manage_system', label: 'Керує системою' }],
        },
    ]);
});

describe('SpecializationsPanel', () => {
    it('shows every dictionary row with its state', async () => {
        renderPanel();

        expect(await screen.findByText('Паяльщик')).toBeInTheDocument();
        expect(screen.getByText('мотальник')).toBeInTheDocument();
        // The retired row offers restore, the active one offers retire.
        expect(screen.getByRole('button', { name: 'Повернути' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Вивести' })).toBeInTheDocument();
    });

    it('retires a post through the API', async () => {
        vi.mocked(staffApi.setSpecializationRetired).mockResolvedValue({ status: 'success' });
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: 'Вивести' }));

        await waitFor(() => {
            expect(staffApi.setSpecializationRetired).toHaveBeenCalledWith(1, true);
        });
    });

    it('flips the pay tier through the API', async () => {
        vi.mocked(staffApi.setSpecializationHighRate).mockResolvedValue({ status: 'success' });
        renderPanel();

        await screen.findByText('Паяльщик');
        // Two rows, two switches, roster order: solderer (high) first.
        const switches = screen.getAllByRole('switch');
        expect(switches[0]).toBeChecked();
        expect(switches[1]).not.toBeChecked();

        await userEvent.click(switches[1]!);

        await waitFor(() => {
            expect(staffApi.setSpecializationHighRate).toHaveBeenCalledWith(2, true);
        });
    });

    it('creates a post from the trimmed input', async () => {
        vi.mocked(staffApi.createSpecialization).mockResolvedValue({ status: 'success' });
        renderPanel();

        await userEvent.type(
            await screen.findByLabelText('Назва нової посади'),
            '  Фрезерувальник  ',
        );
        await userEvent.click(screen.getByRole('button', { name: /Додати/ }));

        // First argument only: TanStack Query hands the mutationFn a context
        // object as its second argument.
        await waitFor(() => {
            expect(vi.mocked(staffApi.createSpecialization).mock.calls[0]![0]).toBe(
                'Фрезерувальник',
            );
        });
    });

    it('refuses a blank name without calling the API', async () => {
        renderPanel();

        await screen.findByText('Паяльщик');
        await userEvent.click(screen.getByRole('button', { name: /Додати/ }));

        expect(staffApi.createSpecialization).not.toHaveBeenCalled();
        expect(screen.getByText('Вкажіть назву посади')).toBeInTheDocument();
    });

    it('offers a drag handle per row — the order drives every report sort', async () => {
        renderPanel();

        expect(
            await screen.findByRole('button', { name: 'Перетягнути: Паяльщик' }),
        ).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Перетягнути: мотальник' })).toBeInTheDocument();
    });

    it('opens the info modal with the holders count', async () => {
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: 'Про посаду: Паяльщик' }));

        expect(screen.getByText('Осіб на посаді')).toBeInTheDocument();
        expect(screen.getByText('7')).toBeInTheDocument();
        expect(screen.getByText('Висока')).toBeInTheDocument();
    });

    it('lists system roles in the server order and shows their rights in a modal', async () => {
        renderPanel();

        // «Директор» heads the list, «Керівник» follows, then «Працівник» —
        // the owner's complaint in batch 10 was seeing the first two swapped.
        const director = await screen.findByRole('button', { name: 'Директор' });
        const keril = screen.getByRole('button', { name: 'Керівник' });
        const worker = screen.getByRole('button', { name: 'Працівник' });
        expect(director.compareDocumentPosition(keril)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
        expect(keril.compareDocumentPosition(worker)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);

        await userEvent.click(keril);

        expect(screen.getByText('Права: Керівник')).toBeInTheDocument();
        expect(screen.getByText('Керує системою')).toBeInTheDocument();
    });
});
