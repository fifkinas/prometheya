import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { directorApi, type Warehouse, type WarehousePerson } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { Badge, Button, Input, Select, useToast } from '@/components/ui';
import { compareWorkers } from '@/lib/roles';

interface WarehousesPanelProps {
    warehouses: Warehouse[];
    canWrite: boolean;
}

type Patch = Parameters<typeof directorApi.updateWarehouse>[1];

/** The keeper picker: nobody, the people a movement may name, and the current one if not among them. */
function keeperOptions(row: Warehouse | null, people: WarehousePerson[]) {
    const options = [
        { value: '', label: 'Без комірника' },
        ...people.map((p) => ({ value: String(p.id), label: p.full_name })),
    ];
    // A keeper the list does not hold (archived since, or hidden from this
    // viewer and answered as «приховано») is still the keeper: shown, not
    // silently replaced by «Без комірника».
    if (row?.keeper_name && !people.some((p) => p.id === row.keeper_worker_id)) {
        options.splice(1, 0, { value: CURRENT, label: row.keeper_name });
    }
    return options;
}

const CURRENT = 'current';

function keeperValue(row: Warehouse, people: WarehousePerson[]): string {
    if (!row.keeper_name) return '';
    return people.some((p) => p.id === row.keeper_worker_id)
        ? String(row.keeper_worker_id)
        : CURRENT;
}

/**
 * «Склади»: the list, adding one, renaming, the keeper, «Зробити основним»,
 * «Вимкнути». There is no delete — a warehouse nobody uses is switched off,
 * and its history stays readable on «Рухи».
 */
export default function WarehousesPanel({ warehouses, canWrite }: WarehousesPanelProps) {
    const queryClient = useQueryClient();
    const toast = useToast();
    const [newName, setNewName] = useState('');
    const [newKeeper, setNewKeeper] = useState('');
    const [nameMissing, setNameMissing] = useState(false);
    const [renaming, setRenaming] = useState<{ id: number; name: string } | null>(null);

    const people = useQuery({
        queryKey: directorKeys.warehousePeople(),
        queryFn: () => directorApi.getWarehousePeople(),
        enabled: canWrite,
        staleTime: 5 * 60 * 1000,
        select: (rows) => [...rows].sort(compareWorkers),
    });
    const roster = people.data ?? [];

    const refresh = () =>
        void queryClient.invalidateQueries({ queryKey: directorKeys.warehouse() });

    const create = useMutation({
        mutationFn: () =>
            directorApi.createWarehouse(newName.trim(), newKeeper ? Number(newKeeper) : null),
        onSuccess: () => {
            setNewName('');
            setNewKeeper('');
            refresh();
        },
        onError: (error: Error) => toast.error(error.message, 6000),
    });

    const update = useMutation({
        mutationFn: ({ id, patch }: { id: number; patch: Patch }) =>
            directorApi.updateWarehouse(id, patch),
        onSuccess: (_answer, { patch }) => {
            if (patch.name !== undefined) setRenaming(null);
            refresh();
        },
        // The server's sentence names the cause and the way out, as in
        // «Основний склад може бути лише один».
        onError: (error: Error) => toast.error(error.message, 6000),
    });

    const add = () => {
        if (!newName.trim()) {
            setNameMissing(true);
            return;
        }
        create.mutate();
    };

    return (
        <div className="flex flex-col gap-4">
            {canWrite && (
                <div className="flex flex-col gap-2 rounded-lg border border-line bg-surface p-4">
                    <div className="grid grid-cols-1 items-end gap-3 sm:grid-cols-[1fr_1fr_auto]">
                        <Input
                            label="Назва нового складу"
                            inputSize="sm"
                            value={newName}
                            maxLength={60}
                            onChange={(e) => {
                                setNewName(e.target.value);
                                setNameMissing(false);
                            }}
                            placeholder="Наприклад: Склад 2"
                            {...(nameMissing && { error: 'Вкажіть назву складу' })}
                        />
                        <Select
                            label="Комірник (необов'язково)"
                            selectSize="sm"
                            value={newKeeper}
                            onChange={(e) => setNewKeeper(e.target.value)}
                            options={keeperOptions(null, roster)}
                        />
                        <Button
                            variant="secondary"
                            size="sm"
                            isLoading={create.isPending}
                            onClick={add}
                        >
                            Додати склад
                        </Button>
                    </div>
                </div>
            )}

            <div className="overflow-x-auto rounded-lg border border-line">
                <table className="w-full min-w-[640px] border-collapse text-sm">
                    <thead className="bg-surface text-left text-xs text-ink-muted">
                        <tr>
                            <th scope="col" className="px-3 py-2 font-semibold">
                                Склад
                            </th>
                            <th scope="col" className="px-3 py-2 font-semibold">
                                Комірник
                            </th>
                            <th scope="col" className="px-3 py-2 font-semibold">
                                Стан
                            </th>
                            {canWrite && (
                                <th scope="col" className="px-3 py-2 font-semibold">
                                    <span className="sr-only">Дії</span>
                                </th>
                            )}
                        </tr>
                    </thead>
                    <tbody>
                        {warehouses.map((row) => {
                            const isRenaming = renaming?.id === row.id;
                            return (
                                <tr key={row.id} className="border-t border-line align-middle">
                                    <th
                                        scope="row"
                                        className="px-3 py-2 text-left font-semibold text-ink"
                                    >
                                        {isRenaming ? (
                                            <div className="flex flex-wrap items-center gap-2">
                                                <div className="w-48">
                                                    <Input
                                                        inputSize="sm"
                                                        aria-label={`Нова назва складу «${row.name}»`}
                                                        value={renaming.name}
                                                        maxLength={60}
                                                        autoFocus
                                                        onChange={(e) =>
                                                            setRenaming({
                                                                id: row.id,
                                                                name: e.target.value,
                                                            })
                                                        }
                                                    />
                                                </div>
                                                <Button
                                                    variant="secondary"
                                                    size="sm"
                                                    disabled={!renaming.name.trim()}
                                                    isLoading={update.isPending}
                                                    onClick={() =>
                                                        update.mutate({
                                                            id: row.id,
                                                            patch: { name: renaming.name.trim() },
                                                        })
                                                    }
                                                >
                                                    Зберегти назву
                                                </Button>
                                                <Button
                                                    variant="ghost"
                                                    size="sm"
                                                    onClick={() => setRenaming(null)}
                                                >
                                                    Скасувати
                                                </Button>
                                            </div>
                                        ) : (
                                            <span className="inline-flex flex-wrap items-center gap-2">
                                                {row.name}
                                                {row.is_default && (
                                                    <Badge tone="accent">Основний</Badge>
                                                )}
                                            </span>
                                        )}
                                    </th>
                                    <td className="px-3 py-2 text-ink-muted">
                                        {canWrite ? (
                                            <div className="w-56">
                                                <Select
                                                    selectSize="sm"
                                                    aria-label={`Комірник складу «${row.name}»`}
                                                    value={keeperValue(row, roster)}
                                                    onChange={(e) => {
                                                        if (e.target.value === CURRENT) return;
                                                        update.mutate({
                                                            id: row.id,
                                                            patch: {
                                                                keeper_worker_id: e.target.value
                                                                    ? Number(e.target.value)
                                                                    : null,
                                                            },
                                                        });
                                                    }}
                                                    options={keeperOptions(row, roster)}
                                                />
                                            </div>
                                        ) : (
                                            (row.keeper_name ?? '-')
                                        )}
                                    </td>
                                    <td className="px-3 py-2">
                                        {row.is_active ? (
                                            <span className="text-ink">Працює</span>
                                        ) : (
                                            <span className="text-ink-muted">Вимкнено</span>
                                        )}
                                    </td>
                                    {canWrite && (
                                        <td className="px-3 py-2">
                                            <div className="flex flex-wrap justify-end gap-1">
                                                {!isRenaming && (
                                                    <Button
                                                        variant="ghost"
                                                        size="sm"
                                                        onClick={() =>
                                                            setRenaming({
                                                                id: row.id,
                                                                name: row.name,
                                                            })
                                                        }
                                                    >
                                                        Перейменувати
                                                    </Button>
                                                )}
                                                {row.is_active && !row.is_default && (
                                                    <Button
                                                        variant="ghost"
                                                        size="sm"
                                                        onClick={() =>
                                                            update.mutate({
                                                                id: row.id,
                                                                patch: { is_default: true },
                                                            })
                                                        }
                                                    >
                                                        Зробити основним
                                                    </Button>
                                                )}
                                                {!row.is_default && (
                                                    <Button
                                                        variant="ghost"
                                                        size="sm"
                                                        onClick={() =>
                                                            update.mutate({
                                                                id: row.id,
                                                                patch: {
                                                                    is_active: !row.is_active,
                                                                },
                                                            })
                                                        }
                                                    >
                                                        {row.is_active ? 'Вимкнути' : 'Увімкнути'}
                                                    </Button>
                                                )}
                                            </div>
                                        </td>
                                    )}
                                </tr>
                            );
                        })}
                    </tbody>
                </table>
            </div>

            <p className="m-0 text-sm text-ink-muted">
                Основний склад відкривається першим у кожній формі, і з нього списують сканування на
                збиранні та книга бригадира. Вимкнути можна лише порожній склад, а основний -
                ніколи: спершу зробіть основним інший.
            </p>
        </div>
    );
}
