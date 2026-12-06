import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ToastProvider } from '@/components/ui';
import { directorApi } from '@/api/director.api';
import type { ComponentRow } from './cardDraft';
import ComponentsEditor from './ComponentsEditor';
import { derivedCellsShown, type CellLine } from './cellLine';

vi.mock('@/api/director.api', () => ({
    directorApi: {
        getMaterials: vi.fn(),
        getMaterialKinds: vi.fn(),
        createMaterial: vi.fn(),
    },
}));

/**
 * «Комплектуючі» and the cells line nobody types («Ж-10», P-184 E4): derived
 * from the article, read-only, with «Задати вручну»; a typed line for the
 * cells' shelf says it was set by hand; a cell bought onto no shelf says why
 * nothing is counted and leads to its card.
 */

const CELLS_SHELF = 41;
const LINKED: CellLine = { code: 'EVE50E', series: 6, parallel: 3, materialId: CELLS_SHELF };

function draw(rows: ComponentRow[], cellLine: CellLine | null, onOpenCell?: () => void) {
    const onChange = vi.fn();
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>{children}</ToastProvider>
        </QueryClientProvider>
    );
    render(
        <ComponentsEditor
            rows={rows}
            onChange={onChange}
            canViewWarehouse
            canManageWarehouse={false}
            cellLine={cellLine}
            {...(onOpenCell ? { onOpenCell } : {})}
        />,
        { wrapper },
    );
    return onChange;
}

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(directorApi.getMaterials).mockResolvedValue([
        { id: CELLS_SHELF, name: 'Елемент EVE50E', current_stock: 500, unit: 'шт', kind: null },
        { id: 7, name: 'Провід 18AWG', current_stock: 40, unit: 'м', kind: null },
    ]);
    vi.mocked(directorApi.getMaterialKinds).mockResolvedValue([]);
});

describe('ComponentsEditor — the cells line («Ж-10» E4)', () => {
    it('linked: the derived line first, read-only, and «Задати вручну» types it in', async () => {
        const onChange = draw([{ material_id: 7, quantity: '1,5' }], LINKED);

        expect(
            screen.getByText('Елементи EVE50E — 18 шт на виріб (за артикулом 6S3P)'),
        ).toBeInTheDocument();
        expect(screen.queryByText(/Задано вручну/)).not.toBeInTheDocument();

        await userEvent.click(screen.getByRole('button', { name: 'Задати вручну' }));
        expect(onChange).toHaveBeenCalledWith([
            { material_id: CELLS_SHELF, quantity: '18' },
            { material_id: 7, quantity: '1,5' },
        ]);
    });

    it('a typed line for the cells shelf wins and says it was set by hand', () => {
        draw([{ material_id: CELLS_SHELF, quantity: '20' }], LINKED);

        expect(screen.getByText('Задано вручну: 20 шт (за артикулом 18)')).toBeInTheDocument();
        expect(screen.queryByText(/шт на виріб/)).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Задати вручну' })).not.toBeInTheDocument();
    });

    it('a cell on no shelf: nothing is counted, and the link opens the cell card', async () => {
        const onOpenCell = vi.fn();
        draw([], { ...LINKED, materialId: null }, onOpenCell);

        expect(
            screen.getByText(
                "Елементи не рахуються: модель «EVE50E» не прив'язана до матеріалу складу",
            ),
        ).toBeInTheDocument();
        await userEvent.click(
            screen.getByRole('button', { name: 'Відкрити картку елемента «EVE50E»' }),
        );
        expect(onOpenCell).toHaveBeenCalledOnce();
    });

    it('without the right to the cell card the sentence stands alone', () => {
        draw([], { ...LINKED, materialId: null });
        expect(screen.getByText(/Елементи не рахуються/)).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Відкрити картку/ })).not.toBeInTheDocument();
    });

    it('a card with no article parts shows no cells line at all', () => {
        draw([{ material_id: 7, quantity: '2' }], null);
        expect(screen.queryByText(/Елементи/)).not.toBeInTheDocument();
        expect(derivedCellsShown(null, [])).toBe(false);
        expect(derivedCellsShown(LINKED, [])).toBe(true);
        expect(derivedCellsShown(LINKED, [{ material_id: CELLS_SHELF, quantity: '' }])).toBe(
            false,
        );
    });
});
