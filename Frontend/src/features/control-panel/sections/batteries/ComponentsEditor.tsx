import { useState } from 'react';
import { Plus, Trash2 } from 'lucide-react';
import { useMutation, useQuery } from '@tanstack/react-query';

import { directorApi, type Material } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { Button, Input, Select, useToast, type SelectOption } from '@/components/ui';
import {
    parseWeight,
    type ComponentRow,
} from '@/features/control-panel/sections/batteries/cardDraft';
import WarehouseMaterialModal from '@/TabletApp/components/modals/WarehouseMaterialModal';

/** The material list's answer for «the shelf does not hold this yet». */
const ADD_MATERIAL = '__add__';

/** What the dictionary deliberately has no row for: «вид не вказано». */
const NO_KIND_GROUP = 'Без виду';

/**
 * The card's cells line («Ж-10», P-184 E4): what the article says about its
 * cells and whether the cell model is bought onto a shelf. The server counts
 * «that material × S·P» among the card's needs by itself; nothing is stored.
 */
export interface CellLine {
    /** The cell code of the article, «EVE50E». */
    code: string;
    series: number;
    parallel: number;
    /** The cell model's «Матеріал складу», or null when it is not linked. */
    materialId: number | null;
}

interface ComponentsEditorProps {
    rows: ComponentRow[];
    onChange: (next: ComponentRow[]) => void;
    /** `view_warehouse` — without it this section has nothing to show. */
    canViewWarehouse: boolean;
    /** `manage_warehouse` — the right «Нова комплектуюча…» actually needs. */
    canManageWarehouse: boolean;
    /** The article's cells, or null when the card has no article parts. */
    cellLine?: CellLine | null;
    /** Opens the cell model's card; absent where the person may not edit it. */
    onOpenCell?: () => void;
}

/** Whether the cells line counts by itself: linked, and no typed line for that shelf. */
export function derivedCellsShown(cellLine: CellLine | null | undefined, rows: ComponentRow[]) {
    return (
        cellLine != null &&
        cellLine.materialId !== null &&
        !rows.some((row) => row.material_id === cellLine.materialId)
    );
}

/**
 * A card's bill of material: which shelves one battery consumes, and how much.
 *
 * One item master and no second directory (owner decision 2): every line points
 * at a `materials` row, so a connector counted here is the same connector the
 * storekeeper counts. What the dictionary of kinds buys is the grouping in the
 * dropdown below — the warehouse is one flat run of names, and «Конектор» over
 * the four connectors is the difference between choosing and hunting.
 *
 * **Nothing is deducted from the warehouse by any of this**, and the section
 * says so where it can be read before anything is typed. The per-warehouse
 * write-off is «Ж-4»; a screen that let a director assume the stock was moving
 * would be worse than no screen.
 */
export default function ComponentsEditor({
    rows,
    onChange,
    canViewWarehouse,
    canManageWarehouse,
    cellLine = null,
    onOpenCell,
}: ComponentsEditorProps) {
    const toast = useToast();

    // Which row opened «Нова комплектуюча…», so the material it creates lands in
    // that row rather than in a list the director has to hunt through again.
    const [newForRow, setNewForRow] = useState<number | null>(null);
    const [newName, setNewName] = useState('');
    const [newUnit, setNewUnit] = useState('шт');
    const [newKind, setNewKind] = useState<string | null>(null);

    const materialsQuery = useQuery({
        queryKey: directorKeys.materials(),
        queryFn: () => directorApi.getMaterials(),
        enabled: canViewWarehouse,
    });
    const kindsQuery = useQuery({
        queryKey: directorKeys.materialKinds(),
        queryFn: () => directorApi.getMaterialKinds(),
        enabled: canViewWarehouse,
    });

    const materials = materialsQuery.data ?? [];
    const kinds = kindsQuery.data ?? [];

    const replace = (index: number, patch: Partial<ComponentRow>) =>
        onChange(rows.map((row, i) => (i === index ? { ...row, ...patch } : row)));

    const choose = (index: number, materialId: number) =>
        replace(index, { material_id: materialId });

    const createMaterial = useMutation({
        mutationFn: () =>
            // Zero on the shelf: this door is a card being described, not a
            // delivery being booked in. The storekeeper's own screen is where a
            // quantity arrives.
            directorApi.createMaterial(newName.trim(), newUnit.trim(), 0, newKind),
        onSuccess: async () => {
            const fresh = await materialsQuery.refetch();
            const added = fresh.data?.find((material) => material.name === newName.trim());
            // Chosen straight away where it can be: the person opened that form
            // because they needed this part on the card in front of them.
            if (added && newForRow !== null) choose(newForRow, added.id);
            setNewForRow(null);
            toast.success(`Комплектуючу «${newName.trim()}» додано`);
        },
        onError: (error: Error) =>
            toast.error(error.message || 'Не вдалося додати комплектуючу', 6000),
    });

    if (!canViewWarehouse) {
        return (
            <p className="text-sm text-ink-muted">
                Комплектуючі бачить той, хто має право на склад
            </p>
        );
    }

    // Grouped by kind, in the warehouse's own order, with everything the
    // dictionary predates under one heading at the end. The dictionary has no
    // «інше» row on purpose — absence is a real answer, not a bucket — so the
    // heading is written here and is not a kind anybody can choose.
    const byKind = (kindCode: string | null) =>
        materials
            .filter((material) => (material.kind ?? null) === kindCode)
            .map((material) => ({ value: String(material.id), label: material.name }));

    const grouped: SelectOption[] = [
        ...kinds.flatMap((kind) =>
            byKind(kind.code).map((option) => ({ ...option, group: kind.label_uk })),
        ),
        ...byKind(null).map((option) => ({ ...option, group: NO_KIND_GROUP })),
    ];

    const optionsFor = (row: ComponentRow): SelectOption[] => [
        { value: '0', label: 'Оберіть комплектуючу' },
        ...grouped,
        // A material retired off the shelf, or one this reader's list has not
        // caught up with, still has to keep the row it is already on: a dropdown
        // that silently drops the value it is showing would repoint the line the
        // moment somebody saved an unrelated field.
        ...(row.material_id > 0 && !materials.some((material) => material.id === row.material_id)
            ? [{ value: String(row.material_id), label: `№${row.material_id} — немає у списку` }]
            : []),
        ...(canManageWarehouse ? [{ value: ADD_MATERIAL, label: 'Нова комплектуюча…' }] : []),
    ];

    const nameOf = (materialId: number): Material | undefined =>
        materials.find((material) => material.id === materialId);

    // «Ж-10» E4: the cells line the server counts by itself, from the article.
    const cellsCount = cellLine ? cellLine.series * cellLine.parallel : 0;
    const showDerived = derivedCellsShown(cellLine, rows);
    const isCellsRow = (row: ComponentRow) =>
        cellLine !== null && cellLine.materialId !== null && row.material_id === cellLine.materialId;

    return (
        <div className="flex flex-col gap-3">
            {materialsQuery.isError && (
                <p className="text-sm text-danger">
                    Склад не завантажився: {materialsQuery.error.message}. Оновіть сторінку — решта
                    картки зберігається і без цього списку.
                </p>
            )}

            {cellLine !== null && cellLine.materialId === null && (
                <div className="flex flex-col gap-1">
                    <p className="m-0 text-sm text-ink">
                        Елементи не рахуються: модель «{cellLine.code}» не прив&apos;язана до
                        матеріалу складу
                    </p>
                    {onOpenCell && (
                        <button
                            type="button"
                            onClick={onOpenCell}
                            className="self-start text-sm font-semibold text-accent-text underline underline-offset-4 hover:no-underline"
                        >
                            Відкрити картку елемента «{cellLine.code}»
                        </button>
                    )}
                </div>
            )}

            {showDerived && cellLine !== null && cellLine.materialId !== null && (
                // Read-only: the line is derived from the article and stored
                // nowhere; «Задати вручну» turns it into a typed line, which wins.
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-line px-3 py-2">
                    <p className="m-0 text-sm text-ink">
                        Елементи {cellLine.code} — {cellsCount} шт на виріб (за артикулом{' '}
                        {cellLine.series}S{cellLine.parallel}P)
                    </p>
                    <Button
                        variant="secondary"
                        size="sm"
                        type="button"
                        onClick={() =>
                            onChange([
                                {
                                    material_id: cellLine.materialId ?? 0,
                                    quantity: String(cellsCount),
                                },
                                ...rows,
                            ])
                        }
                    >
                        Задати вручну
                    </Button>
                </div>
            )}

            {rows.length === 0 && (
                <p className="text-sm text-ink-muted">
                    Комплектуючих ще не вказано. Додайте позицію — це опис картки, а не рух по
                    складу.
                </p>
            )}

            {rows.map((row, index) => {
                const material = nameOf(row.material_id);
                return (
                    // The index is the key because a half-filled row has no
                    // identity of its own until a material is chosen, and two
                    // rows may legally sit empty side by side while one is being
                    // filled in.
                    <div key={index} className="flex flex-col gap-1">
                    <div className="flex items-end gap-2">
                        <div className="min-w-0 flex-1">
                            <Select
                                {...(index === 0 ? { label: 'Комплектуюча' } : {})}
                                selectSize="sm"
                                value={String(row.material_id)}
                                options={optionsFor(row)}
                                onChange={(e) => {
                                    const chosen = e.target.value;
                                    if (chosen === ADD_MATERIAL) {
                                        setNewName('');
                                        setNewUnit('шт');
                                        setNewKind(null);
                                        setNewForRow(index);
                                        return;
                                    }
                                    choose(index, Number(chosen));
                                }}
                            />
                        </div>
                        <div className="w-28 shrink-0">
                            <Input
                                {...(index === 0 ? { label: 'На одну' } : {})}
                                inputSize="sm"
                                type="tel"
                                inputMode="decimal"
                                value={row.quantity}
                                onChange={(e) =>
                                    replace(index, { quantity: parseWeight(e.target.value) })
                                }
                                {...(material ? { hint: material.unit } : {})}
                            />
                        </div>
                        <Button
                            variant="ghost"
                            size="sm"
                            type="button"
                            className="mb-1 shrink-0"
                            aria-label={`Прибрати «${material?.name || 'позицію'}»`}
                            onClick={() => onChange(rows.filter((_, i) => i !== index))}
                        >
                            <Trash2 size={14} aria-hidden="true" />
                        </Button>
                    </div>
                    {/* «Ж-10» E4: the typed line for the cells' shelf wins over
                        the derived one, and says what the article would count. */}
                    {isCellsRow(row) && row.quantity !== '' && (
                        <p className="m-0 text-xs text-ink-muted">
                            Задано вручну: {row.quantity} шт (за артикулом {cellsCount})
                        </p>
                    )}
                    </div>
                );
            })}

            <Button
                variant="secondary"
                size="sm"
                type="button"
                className="self-start"
                onClick={() => onChange([...rows, { material_id: 0, quantity: '' }])}
            >
                <Plus size={14} aria-hidden="true" />
                Додати позицію
            </Button>

            <p className="text-xs text-ink-subtle">
                Поки що лише зберігається; списання зі складу — окремим етапом
            </p>

            {newForRow !== null && (
                <WarehouseMaterialModal
                    isOpen
                    isCreate
                    editName={newName}
                    setEditName={setNewName}
                    editUnit={newUnit}
                    setEditUnit={setNewUnit}
                    editKind={newKind}
                    setEditKind={setNewKind}
                    isSubmitting={createMaterial.isPending}
                    onClose={() => setNewForRow(null)}
                    onSubmit={() => createMaterial.mutate()}
                />
            )}
        </div>
    );
}
