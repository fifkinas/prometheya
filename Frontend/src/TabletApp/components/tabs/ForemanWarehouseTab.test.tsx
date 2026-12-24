import { onlineManager, QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError, NetworkError, NOT_SENT_OFFLINE } from '@/api/client';
import { foremanApi, type ForemanMove, type ForemanWarehouse } from '@/api/foreman.api';
import ForemanWarehouseTab from './ForemanWarehouseTab';

/**
 * «Склад» on the foreman's phone («Ж-4b»).
 *
 * What is pinned: the picker reads in Ukrainian order; the form sends a
 * positive number and the warehouse it shows; a write the server refused, or
 * one that never came back, keeps the form open and says why (invariant 29);
 * only a written one closes it, and «Мої рухи» is read again.
 */

vi.mock('@/api/foreman.api', async (importOriginal) => {
    const actual = await importOriginal<typeof import('@/api/foreman.api')>();
    return {
        ...actual,
        foremanApi: {
            ...actual.foremanApi,
            getWarehouseMaterials: vi.fn(),
            getWarehouseList: vi.fn(),
            getMyMoves: vi.fn(),
            recordWarehouseMove: vi.fn(),
        },
    };
});

const MAIN: ForemanWarehouse = { id: 1, name: 'Основний', is_default: true };
const SECOND: ForemanWarehouse = { id: 2, name: 'Склад 2', is_default: false };

// In code-point order «І» (U+0406) comes before «А» (U+0410); in Ukrainian it does not.
const MATERIALS = [
    { id: 3, name: 'Провід ПВ-3', unit: 'м' },
    { id: 2, name: 'Ізолента', unit: 'шт' },
    { id: 1, name: 'Аркуш нікелю', unit: 'кг' },
];

const TAKEN: ForemanMove = {
    id: 40,
    at: '2026-10-23T11:05:00+03:00',
    tx_type: 'OUT',
    type_label: 'Видача',
    material: { id: 3, name: 'Провід ПВ-3', unit: 'м' },
    amount: -2.5,
    warehouse: { id: 1, name: 'Основний' },
    note: null,
    confirmed: false,
};

function renderTab() {
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={client}>
            <ForemanWarehouseTab />
        </QueryClientProvider>,
    );
}

async function openForm(button: 'Взяв зі складу' | 'Повернув на склад') {
    await userEvent.click(screen.getByRole('button', { name: button }));
    return screen.findByRole('dialog', { name: button });
}

/** Pick «Провід ПВ-3» and type 2,5 — the comma a Ukrainian keyboard gives. */
async function fillTheForm(dialog: HTMLElement) {
    await within(dialog).findByRole('option', { name: 'Провід ПВ-3, м' });
    await userEvent.selectOptions(within(dialog).getByLabelText('Матеріал'), '3');
    await userEvent.type(within(dialog).getByLabelText(/^Кількість/), '2,5');
}

beforeEach(() => {
    vi.mocked(foremanApi.getWarehouseMaterials).mockReset().mockResolvedValue(MATERIALS);
    vi.mocked(foremanApi.getWarehouseList).mockReset().mockResolvedValue([MAIN]);
    vi.mocked(foremanApi.getMyMoves).mockReset().mockResolvedValue([]);
    vi.mocked(foremanApi.recordWarehouseMove).mockReset();
});
afterEach(() => onlineManager.setOnline(true));

describe('«Мої рухи»', () => {
    it('says each line in the warehouse’s words, with the comma and the unit', async () => {
        vi.mocked(foremanApi.getMyMoves).mockResolvedValue([
            TAKEN,
            {
                ...TAKEN,
                id: 41,
                tx_type: 'RETURN',
                amount: 1,
                confirmed: true,
                note: 'залишок',
            },
        ]);
        renderTab();

        const lines = await screen.findAllByRole('listitem');
        expect(lines).toHaveLength(2);
        expect(lines[0]).toHaveTextContent('Взяв зі складу');
        expect(lines[0]).toHaveTextContent('2,5 м Провід ПВ-3');
        expect(lines[0]).toHaveTextContent('Не підтверджено');
        expect(lines[1]).toHaveTextContent('Повернув на склад');
        expect(lines[1]).toHaveTextContent('Підтверджено');
        expect(lines[1]).toHaveTextContent('залишок');
        // One warehouse: its name on every line would be noise.
        expect(lines[0]).not.toHaveTextContent('Основний');
    });

    it('names the warehouse once there is more than one', async () => {
        vi.mocked(foremanApi.getWarehouseList).mockResolvedValue([MAIN, SECOND]);
        vi.mocked(foremanApi.getMyMoves).mockResolvedValue([TAKEN]);
        renderTab();

        expect(await screen.findByRole('listitem')).toHaveTextContent('Основний');
    });
});

describe('the take-or-return form', () => {
    it('offers the materials in Ukrainian order', async () => {
        renderTab();
        const dialog = await openForm('Взяв зі складу');

        await within(dialog).findByRole('option', { name: 'Провід ПВ-3, м' });
        const names = within(dialog)
            .getAllByRole('option')
            .map((option) => option.textContent)
            .filter((name) => name !== 'Оберіть матеріал');
        expect(names).toEqual(['Аркуш нікелю, кг', 'Ізолента, шт', 'Провід ПВ-3, м']);
    });

    it('says why the button is greyed until a material and a quantity are given', async () => {
        renderTab();
        const dialog = await openForm('Взяв зі складу');
        const record = within(dialog).getByRole('button', { name: 'Записати видачу' });

        expect(
            await within(dialog).findByText('Оберіть матеріал', { selector: 'p' }),
        ).toBeVisible();
        expect(record).toBeDisabled();

        await fillTheForm(dialog);

        expect(record).toBeEnabled();
        expect(within(dialog).getByText('Буде записано: 2,5 м')).toBeInTheDocument();
    });

    it('closes only when the take is written, and «Мої рухи» is read again', async () => {
        vi.mocked(foremanApi.getMyMoves).mockResolvedValueOnce([]).mockResolvedValue([TAKEN]);
        vi.mocked(foremanApi.recordWarehouseMove).mockResolvedValue(TAKEN);
        renderTab();
        expect(await screen.findByText('Ще нічого не записано')).toBeInTheDocument();
        const dialog = await openForm('Взяв зі складу');
        await fillTheForm(dialog);

        await userEvent.click(within(dialog).getByRole('button', { name: 'Записати видачу' }));

        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
        expect(foremanApi.recordWarehouseMove).toHaveBeenCalledWith('take', {
            material_id: 3,
            quantity: 2.5,
            warehouse_id: 1,
        });
        expect(await screen.findByRole('listitem')).toHaveTextContent('2,5 м Провід ПВ-3');
        expect(foremanApi.getMyMoves).toHaveBeenCalledTimes(2);
    });

    it('keeps a refused write open with the server’s sentence and reports nothing done', async () => {
        const shelf = 'Недостатньо на «Основний»: залишок 1 м, потрібно 2,5';
        vi.mocked(foremanApi.recordWarehouseMove).mockRejectedValue(
            new ApiError(409, { detail: shelf }),
        );
        renderTab();
        const dialog = await openForm('Взяв зі складу');
        await fillTheForm(dialog);

        await userEvent.click(within(dialog).getByRole('button', { name: 'Записати видачу' }));

        expect(await within(dialog).findByRole('alert')).toHaveTextContent(shelf);
        expect(screen.getByRole('dialog')).toBeInTheDocument();
        // What was typed is still there to correct, and nothing was re-read.
        expect(within(dialog).getByLabelText(/^Кількість/)).toHaveValue('2,5');
        expect(foremanApi.getMyMoves).toHaveBeenCalledTimes(1);
        expect(screen.getByText('Ще нічого не записано')).toBeInTheDocument();
    });

    it('sends him to «Мої рухи» when the answer never came back, reads it again, and keeps the form', async () => {
        vi.mocked(foremanApi.recordWarehouseMove).mockRejectedValue(
            new Error("Помилка з'єднання з сервером. Перевірте підключення."),
        );
        renderTab();
        const dialog = await openForm('Взяв зі складу');
        await fillTheForm(dialog);

        await userEvent.click(within(dialog).getByRole('button', { name: 'Записати видачу' }));

        expect(await within(dialog).findByRole('alert')).toHaveTextContent(
            "Немає зв'язку - перевірте «Мої рухи», перш ніж повторити",
        );
        expect(screen.getByRole('dialog')).toBeInTheDocument();
        // The take may have been written with its answer lost: the list is
        // read again, where a refusal (an answer) leaves it alone.
        await waitFor(() => expect(foremanApi.getMyMoves).toHaveBeenCalledTimes(2));
    });

    it('refuses a take pressed offline at once, and never writes it by itself later («АУ-1»)', async () => {
        vi.mocked(foremanApi.recordWarehouseMove).mockRejectedValue(
            new NetworkError(NOT_SENT_OFFLINE),
        );
        renderTab();
        const dialog = await openForm('Взяв зі складу');
        await fillTheForm(dialog);
        act(() => onlineManager.setOnline(false));

        await userEvent.click(within(dialog).getByRole('button', { name: 'Записати видачу' }));

        // Nothing left the phone, so there is nothing to look for in «Мої рухи».
        expect(await within(dialog).findByRole('alert')).toHaveTextContent(NOT_SENT_OFFLINE);
        expect(foremanApi.recordWarehouseMove).toHaveBeenCalledTimes(1);

        act(() => onlineManager.setOnline(true));
        await act(async () => void (await new Promise((done) => setTimeout(done, 100))));
        expect(foremanApi.recordWarehouseMove).toHaveBeenCalledTimes(1);
        expect(within(dialog).getByLabelText(/^Кількість/)).toHaveValue('2,5');
    });

    it('says a refusal that came without a sentence in Ukrainian («АУ-1»)', async () => {
        vi.mocked(foremanApi.recordWarehouseMove).mockRejectedValue(new ApiError(502, {}));
        renderTab();
        const dialog = await openForm('Взяв зі складу');
        await fillTheForm(dialog);

        await userEvent.click(within(dialog).getByRole('button', { name: 'Записати видачу' }));

        expect((await within(dialog).findByRole('alert')).textContent).not.toMatch(/[A-Za-z]{3,}/);
    });

    it('asks for the warehouse only when there is a choice, and a return goes where it says', async () => {
        vi.mocked(foremanApi.getWarehouseList).mockResolvedValue([MAIN, SECOND]);
        vi.mocked(foremanApi.recordWarehouseMove).mockResolvedValue({
            ...TAKEN,
            tx_type: 'RETURN',
            amount: 2.5,
            warehouse: { id: 2, name: 'Склад 2' },
        });
        renderTab();
        const dialog = await openForm('Повернув на склад');
        await fillTheForm(dialog);
        const chooser = await within(dialog).findByLabelText('Склад');
        expect(chooser).toHaveValue('1');

        await userEvent.selectOptions(chooser, '2');
        await userEvent.type(within(dialog).getByLabelText(/^Примітка/), '  не знадобилось ');
        await userEvent.click(within(dialog).getByRole('button', { name: 'Записати повернення' }));

        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
        expect(foremanApi.recordWarehouseMove).toHaveBeenCalledWith('return', {
            material_id: 3,
            quantity: 2.5,
            warehouse_id: 2,
            note: 'не знадобилось',
        });
    });

    it('has no warehouse chooser with one warehouse', async () => {
        renderTab();
        const dialog = await openForm('Взяв зі складу');
        await fillTheForm(dialog);

        expect(within(dialog).queryByLabelText('Склад')).not.toBeInTheDocument();
    });
});
