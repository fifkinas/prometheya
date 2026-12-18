import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Pencil } from 'lucide-react';

import { catalogThumbUrl } from '@/api/catalog.api';
import { directorApi, type Material, type Warehouse } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { CatalogThumb } from '@/components/ui/CatalogThumb';
import { Button, EmptyState, Input } from '@/components/ui';
import { amount as quantityWords } from '@/features/control-panel/sections/orders/amount';

import { shelfOf } from './stock';
import type { StockAction } from './useStockActions';
import { useChangedRows } from './useChangedRows';

interface StockPanelProps {
    materials: Material[];
    /** The columns: the switched-on warehouses, the default first. */
    warehouses: Warehouse[];
    canWrite: boolean;
    canTransfer: boolean;
    onAction: (material: Material, action: StockAction) => void;
    onEdit: (material: Material) => void;
}

/** A cell's number: the unit has its own column, so the orders' helper without one. */
function cellNumber(value: number): string {
    return quantityWords(value, '');
}

/**
 * «Залишки»: a table, not a card grid — a material is read across its
 * warehouses, and twenty cards cannot be compared at a glance the way twenty
 * rows of one column can. One column per switched-on warehouse and the total;
 * the four movements on each row.
 */
export default function StockPanel({
    materials,
    warehouses,
    canWrite,
    canTransfer,
    onAction,
    onEdit,
}: StockPanelProps) {
    const [search, setSearch] = useState('');
    const kinds = useQuery({
        queryKey: directorKeys.materialKinds(),
        queryFn: () => directorApi.getMaterialKinds(),
        staleTime: 5 * 60 * 1000,
    });
    const kindLabel = useMemo(
        () => new Map((kinds.data ?? []).map((k) => [k.code, k.label_uk])),
        [kinds.data],
    );

    // A row flashes once when its numbers move — whoever moved them.
    const stamps = useMemo(
        () =>
            new Map(
                materials.map((m) => [
                    m.id,
                    `${m.current_stock}|${(m.stocks ?? []).map((s) => `${s.warehouse_id}:${s.quantity}`).join(',')}`,
                ]),
            ),
        [materials],
    );
    const changed = useChangedRows(stamps);

    const needle = search.trim().toLowerCase();
    const shown = needle
        ? materials.filter((m) => m.name.toLowerCase().includes(needle))
        : materials;

    if (materials.length === 0) {
        return (
            <EmptyState
                title="Склад порожній"
                description={
                    canWrite
                        ? 'Додайте перший матеріал кнопкою «Додати матеріал» угорі.'
                        : 'Матеріалів ще немає.'
                }
            />
        );
    }

    return (
        <div className="flex flex-col gap-3">
            <div className="flex flex-wrap items-end gap-3">
                <div className="w-full sm:w-72">
                    <Input
                        inputSize="sm"
                        aria-label="Пошук матеріалу"
                        placeholder="Пошук матеріалу…"
                        value={search}
                        onChange={(e) => setSearch(e.target.value)}
                    />
                </div>
                {canWrite && !canTransfer && (
                    <p className="m-0 text-sm text-ink-muted">
                        «Перемістити» запрацює, коли буде другий склад - додайте його на вкладці
                        «Склади».
                    </p>
                )}
            </div>

            {shown.length === 0 ? (
                <p className="m-0 p-6 text-center text-sm text-ink-muted">
                    За запитом «{search.trim()}» немає жодного матеріалу.
                </p>
            ) : (
                // The table scrolls inside its own box: at 375px the page itself
                // never scrolls sideways, and the name column stays readable.
                <div className="overflow-x-auto rounded-lg border border-line">
                    <table className="w-full min-w-[720px] border-collapse text-sm">
                        <thead className="bg-surface text-left text-xs text-ink-muted">
                            <tr>
                                <th scope="col" className="px-3 py-2 font-semibold">
                                    <span className="sr-only">Фото</span>
                                </th>
                                <th scope="col" className="px-3 py-2 font-semibold">
                                    Матеріал
                                </th>
                                <th scope="col" className="px-3 py-2 font-semibold">
                                    Вид
                                </th>
                                <th scope="col" className="px-3 py-2 font-semibold">
                                    Од.
                                </th>
                                {warehouses.map((w) => (
                                    <th
                                        key={w.id}
                                        scope="col"
                                        className="px-3 py-2 text-right font-semibold"
                                    >
                                        {w.name}
                                    </th>
                                ))}
                                <th scope="col" className="px-3 py-2 text-right font-semibold">
                                    Разом
                                </th>
                                {canWrite && (
                                    <th scope="col" className="px-3 py-2 font-semibold">
                                        <span className="sr-only">Дії</span>
                                    </th>
                                )}
                            </tr>
                        </thead>
                        <tbody>
                            {shown.map((mat) => {
                                const isOut = mat.current_stock <= 0;
                                return (
                                    <tr
                                        key={mat.id}
                                        data-flash={changed.has(mat.id) || undefined}
                                        className="border-t border-line align-middle"
                                    >
                                        <td className="px-3 py-2">
                                            <CatalogThumb
                                                src={catalogThumbUrl('material', mat.id, mat.media)}
                                                label={mat.name}
                                                size="sm"
                                            />
                                        </td>
                                        <th
                                            scope="row"
                                            className="min-w-[160px] px-3 py-2 text-left font-semibold text-ink break-words"
                                        >
                                            {mat.name}
                                        </th>
                                        <td className="px-3 py-2 text-ink-muted">
                                            {mat.kind ? (kindLabel.get(mat.kind) ?? mat.kind) : '-'}
                                        </td>
                                        <td className="px-3 py-2 text-ink-muted">{mat.unit}</td>
                                        {warehouses.map((w) => (
                                            <td
                                                key={w.id}
                                                className="px-3 py-2 text-right tnum text-ink"
                                            >
                                                {cellNumber(shelfOf(mat, w.id))}
                                            </td>
                                        ))}
                                        <td
                                            className={`px-3 py-2 text-right font-semibold tnum ${isOut ? 'text-danger' : 'text-ink'}`}
                                            aria-label={`Разом ${quantityWords(mat.current_stock, mat.unit)}`}
                                        >
                                            {cellNumber(mat.current_stock)}
                                        </td>
                                        {canWrite && (
                                            <td className="px-3 py-2">
                                                <div className="flex flex-wrap justify-end gap-1">
                                                    <Button
                                                        variant="ghost"
                                                        size="sm"
                                                        onClick={() => onAction(mat, 'IN')}
                                                    >
                                                        Прихід
                                                    </Button>
                                                    <Button
                                                        variant="ghost"
                                                        size="sm"
                                                        disabled={isOut}
                                                        onClick={() => onAction(mat, 'OUT')}
                                                    >
                                                        Видати
                                                    </Button>
                                                    <Button
                                                        variant="ghost"
                                                        size="sm"
                                                        onClick={() => onAction(mat, 'RETURN')}
                                                    >
                                                        Повернення
                                                    </Button>
                                                    <Button
                                                        variant="ghost"
                                                        size="sm"
                                                        disabled={!canTransfer || isOut}
                                                        onClick={() => onAction(mat, 'TRANSFER')}
                                                    >
                                                        Перемістити
                                                    </Button>
                                                    <button
                                                        type="button"
                                                        onClick={() => onEdit(mat)}
                                                        aria-label={`Редагувати матеріал ${mat.name}`}
                                                        className="flex h-9 w-9 shrink-0 cursor-pointer items-center justify-center rounded-md border-none bg-transparent text-ink-subtle transition-colors hover:text-ink"
                                                    >
                                                        <Pencil size={16} aria-hidden="true" />
                                                    </button>
                                                </div>
                                            </td>
                                        )}
                                    </tr>
                                );
                            })}
                        </tbody>
                    </table>
                </div>
            )}
        </div>
    );
}
