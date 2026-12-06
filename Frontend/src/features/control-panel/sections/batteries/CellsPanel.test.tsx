import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import CellsPanel from './CellsPanel';
import { directorApi, type BatteryCell } from '@/api/director.api';

vi.mock('@/api/director.api', () => ({
    directorApi: {
        getCells: vi.fn(),
        createCell: vi.fn(),
        updateCell: vi.fn(),
        setCellActive: vi.fn(),
        deleteCell: vi.fn(),
        getCellManufacturers: vi.fn(),
        createCellManufacturer: vi.fn(),
        getMaterials: vi.fn(),
    },
}));

/** A seeded cell with everything the constructor needs to derive label lines. */
const EVE: BatteryCell = {
    id: 3,
    code: 'EVE50E',
    manufacturer_code: 'eve',
    manufacturer: 'EVE',
    model: 'INR21700-50E',
    form_factor: '21700',
    chemistry: 'Li-ion',
    capacity_mah: 5000,
    nominal_voltage_mv: 3600,
    max_discharge_ma: 10000,
    datasheet_url: 'https://example.com/eve50e.pdf',
    is_active: true,
};

/**
 * The other real state of this table: a code the migration lifted out of a
 * legacy article. It arrives retired, with no maker to attach it to and none of
 * the three electrical values, and the directory is where it is finished.
 */
const CAPTURED: BatteryCell = {
    id: 4,
    code: 'P42A',
    manufacturer_code: null,
    manufacturer: 'Виробник не вказано',
    model: null,
    form_factor: '21700',
    chemistry: null,
    capacity_mah: null,
    nominal_voltage_mv: null,
    max_discharge_ma: null,
    datasheet_url: null,
    is_active: false,
};

function renderPanel({ canManage = true }: { canManage?: boolean } = {}) {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    return { queryClient, ...render(<CellsPanel canManage={canManage} />, { wrapper }) };
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(directorApi.getCells).mockResolvedValue([EVE, CAPTURED]);
    vi.mocked(directorApi.getMaterials).mockResolvedValue([]);
    vi.mocked(directorApi.getCellManufacturers).mockResolvedValue([
        { id: 1, code: 'eve', name: 'EVE', display_order: 1, is_active: true },
        { id: 2, code: 'samsung', name: 'Samsung', display_order: 2, is_active: true },
    ]);
    vi.mocked(directorApi.setCellActive).mockResolvedValue({ status: 'success', data: EVE });
    vi.mocked(directorApi.deleteCell).mockResolvedValue({
        status: 'success',
        data: { id: 4, code: 'P42A' },
    });
    vi.mocked(directorApi.createCell).mockResolvedValue({ status: 'success', data: CAPTURED });
    vi.mocked(directorApi.updateCell).mockResolvedValue({ status: 'success', data: EVE });
});

describe('the cell directory', () => {
    it('asks for the retired rows too, because this is where they are revived', async () => {
        renderPanel();
        await screen.findByText('EVE50E');

        expect(directorApi.getCells).toHaveBeenCalledWith(true);
        expect(screen.getByText('Виведений')).toBeInTheDocument();
    });

    it('prints the maker, the form factor and the model of a finished cell', async () => {
        renderPanel();

        expect(await screen.findByText('EVE · 21700 · INR21700-50E')).toBeInTheDocument();
        expect(screen.getByText('5000 мАг · 3600 мВ · 10000 мА')).toBeInTheDocument();
        expect(screen.getByRole('link', { name: 'Datasheet' })).toHaveAttribute(
            'href',
            'https://example.com/eve50e.pdf',
        );
    });

    it('says a cell with no measurements will feed the constructor nothing', async () => {
        renderPanel();
        await screen.findByText('P42A');

        expect(
            screen.getByText(
                /характеристики не вказано — конструктор не зможе підставити рядки наклейки/,
            ),
        ).toBeInTheDocument();
        // The maker slot is the server's own wording, not a second one invented
        // here for the same fact.
        expect(screen.getByText('Виробник не вказано · 21700')).toBeInTheDocument();
    });

    it('names which measurement is missing when only some of the three are', async () => {
        vi.mocked(directorApi.getCells).mockResolvedValue([{ ...EVE, nominal_voltage_mv: null }]);
        renderPanel();
        await screen.findByText('EVE50E');

        expect(
            screen.getByText(
                /не вказано: напругу — конструктор не зможе підставити рядки наклейки/,
            ),
        ).toBeInTheDocument();
    });

    it('offers none of the editing to a viewer who may only read the dictionary', async () => {
        renderPanel({ canManage: false });
        await screen.findByText('EVE50E');

        expect(screen.queryByRole('button', { name: 'Новий елемент' })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Змінити' })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Вивести' })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Видалити елемент/ })).not.toBeInTheDocument();
    });
});

describe('taking a cell out of the constructor', () => {
    it('retires it and refetches the two lists that quote it', async () => {
        const { queryClient } = renderPanel();
        const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
        await screen.findByText('EVE50E');

        await userEvent.click(screen.getByRole('button', { name: 'Вивести' }));

        await waitFor(() => expect(directorApi.setCellActive).toHaveBeenCalledWith(3, false));
        const keys = invalidate.mock.calls.map((call) => JSON.stringify(call[0]?.queryKey));
        expect(keys).toContain(JSON.stringify(['director', 'cells']));
        // The card prints the maker of the cell its article names, and the
        // foreman's picker groups by that maker.
        expect(keys).toContain(JSON.stringify(['director', 'batteries']));
        expect(keys).toContain(JSON.stringify(['foreman', 'batteries', 'active']));
    });

    it('brings a retired one back under the other label', async () => {
        renderPanel();
        await screen.findByText('P42A');

        await userEvent.click(screen.getByRole('button', { name: 'Повернути' }));

        await waitFor(() => expect(directorApi.setCellActive).toHaveBeenCalledWith(4, true));
    });
});

describe('deleting a cell', () => {
    const deleteButton = () => screen.getByRole('button', { name: 'Видалити елемент «P42A»' });

    it('points at the reversible half and will not fire until the code is retyped', async () => {
        renderPanel();
        await screen.findByText('P42A');

        await userEvent.click(deleteButton());
        const dialog = await screen.findByRole('dialog');

        expect(within(dialog).getByText(/«Вивести»/)).toBeInTheDocument();
        expect(within(dialog).getByText(/код елемента є частиною артикула/)).toBeInTheDocument();

        const go = within(dialog).getByRole('button', { name: 'Видалити назавжди' });
        expect(go).toBeDisabled();

        await userEvent.type(screen.getByLabelText(/Щоб підтвердити, введіть «P42A»/), 'P42A');
        expect(go).toBeEnabled();

        await userEvent.click(go);
        await waitFor(() => expect(directorApi.deleteCell).toHaveBeenCalledWith(4));
    });

    it('deletes nothing when the confirmation is declined', async () => {
        renderPanel();
        await screen.findByText('P42A');

        await userEvent.click(deleteButton());
        await userEvent.click(await screen.findByRole('button', { name: 'Скасувати' }));

        await waitFor(() => expect(directorApi.deleteCell).not.toHaveBeenCalled());
    });

    it('says in the server’s own words that a cell in use may not go', async () => {
        vi.mocked(directorApi.deleteCell).mockRejectedValue(
            new Error('Елемент використовується в картках батарей — виведіть його з ужитку'),
        );
        renderPanel();
        await screen.findByText('P42A');

        await userEvent.click(deleteButton());
        await userEvent.type(screen.getByLabelText(/Щоб підтвердити/), 'P42A');
        await userEvent.click(
            within(await screen.findByRole('dialog')).getByRole('button', {
                name: 'Видалити назавжди',
            }),
        );

        expect(
            await screen.findByText(
                'Елемент використовується в картках батарей — виведіть його з ужитку',
            ),
        ).toBeInTheDocument();
    });
});

describe('the cell form', () => {
    it('uppercases the code and the form factor as they are typed', async () => {
        renderPanel();
        await screen.findByText('EVE50E');

        await userEvent.click(screen.getByRole('button', { name: 'Новий елемент' }));
        await userEvent.type(screen.getByLabelText('Код елемента'), 'p42a');
        await userEvent.type(screen.getByLabelText('Форм-фактор'), 'shp320');

        expect(screen.getByLabelText('Код елемента')).toHaveValue('P42A');
        expect(screen.getByLabelText('Форм-фактор')).toHaveValue('SHP320');
    });

    it('sends the maker as a code and an untyped measurement as nothing at all', async () => {
        renderPanel();
        await screen.findByText('EVE50E');

        await userEvent.click(screen.getByRole('button', { name: 'Новий елемент' }));
        await userEvent.type(screen.getByLabelText('Код елемента'), 'P42A');
        await userEvent.type(screen.getByLabelText('Форм-фактор'), '21700');
        await userEvent.selectOptions(screen.getByLabelText('Виробник'), 'samsung');
        await userEvent.type(screen.getByLabelText('Ємність, мАг'), '4200');
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        await waitFor(() =>
            expect(directorApi.createCell).toHaveBeenCalledWith({
                code: 'P42A',
                manufacturer_code: 'samsung',
                model: null,
                form_factor: '21700',
                chemistry: null,
                capacity_mah: 4200,
                nominal_voltage_mv: null,
                max_discharge_ma: null,
                datasheet_url: null,
                material_id: null,
            }),
        );
    });

    it('shows the code of an existing cell as something that cannot be retyped', async () => {
        renderPanel();
        await screen.findByText('EVE50E');

        await userEvent.click(screen.getAllByRole('button', { name: 'Змінити' })[0]!);

        expect(screen.getByLabelText('Код елемента')).toBeDisabled();
        expect(screen.getByText('Код не змінюється: він є частиною артикулів')).toBeInTheDocument();
    });

    it('keeps the form open and quotes the refusal when the server says no', async () => {
        vi.mocked(directorApi.updateCell).mockRejectedValue(
            new Error('Напруга елемента — ціле число мВ, більше за нуль'),
        );
        renderPanel();
        await screen.findByText('EVE50E');

        await userEvent.click(screen.getAllByRole('button', { name: 'Змінити' })[0]!);
        await userEvent.click(screen.getByRole('button', { name: 'Зберегти' }));

        expect(
            await screen.findByText('Напруга елемента — ціле число мВ, більше за нуль'),
        ).toBeInTheDocument();
        expect(screen.getByLabelText('Форм-фактор')).toBeInTheDocument();
    });
});
