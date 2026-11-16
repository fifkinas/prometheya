import { useState } from 'react';
import { keepPreviousData, useMutation, useQuery } from '@tanstack/react-query';
import { FileSpreadsheet } from 'lucide-react';

import { directorApi, type Material, type Warehouse, type WarehouseMove } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { Button, Input, Select } from '@/components/ui';
import { amount as quantityWords } from '@/features/control-panel/sections/orders/amount';
import { formatFullDate, todayKyivISO } from '@/lib/date';
import { serialForPeople } from '@/lib/serial';

/** The ledger's types in the words the server uses for them (`TX_WORDS`). */
const TYPES = [
    { value: '', label: 'Усі типи' },
    { value: 'IN', label: 'Прихід' },
    { value: 'OUT', label: 'Видача' },
    { value: 'RETURN', label: 'Повернення' },
    { value: 'TRANSFER', label: 'Переміщення' },
    { value: 'AUTO_SPEND', label: 'Списання' },
];

interface MovesPanelProps {
    materials: Material[];
    /** Every warehouse, switched-off ones too: their history stays readable. */
    warehouses: Warehouse[];
}

/** «23.10.2026 14:05» in Kyiv time, whatever the browser's zone. */
function when(iso: string | null): string {
    if (!iso) return '—';
    return new Date(iso).toLocaleString('uk-UA', {
        timeZone: 'Europe/Kyiv',
        day: '2-digit',
        month: '2-digit',
        year: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
    });
}

/** «Склад 1», or «Склад 1 → Склад 2» for a leg of a transfer. */
function place(row: WarehouseMove): string {
    if (!row.transfer) return row.warehouse.name;
    return `${row.transfer.from?.name ?? '?'} → ${row.transfer.to?.name ?? '?'}`;
}

/** «+50 м» / «−3 шт»: the sign is the direction, a real minus sign. */
function signed(row: WarehouseMove): string {
    const words = quantityWords(Math.abs(row.amount), row.material.unit);
    if (row.amount > 0) return `+${words}`;
    if (row.amount < 0) return `−${words}`;
    return words;
}

/**
 * «Рухи»: every movement of the period, newest first, filtered by warehouse,
 * material and type; two weeks when no days are chosen (the server's default,
 * said back in the line under the filters). «Excel за період» takes the same
 * two days and the warehouse.
 */
export default function MovesPanel({ materials, warehouses }: MovesPanelProps) {
    const today = todayKyivISO();
    const [warehouseId, setWarehouseId] = useState('');
    const [materialId, setMaterialId] = useState('');
    const [txType, setTxType] = useState('');
    const [dateFrom, setDateFrom] = useState('');
    const [dateTo, setDateTo] = useState('');

    const badPeriod = dateFrom !== '' && dateTo !== '' && dateFrom > dateTo;
    const filters = {
        warehouseId: warehouseId ? Number(warehouseId) : null,
        materialId: materialId ? Number(materialId) : null,
        txType: txType || null,
        dateFrom,
        dateTo,
    };
    const moves = useQuery({
        queryKey: directorKeys.warehouseTransactions(filters),
        queryFn: () => directorApi.getWarehouseMoves(filters),
        enabled: !badPeriod,
        // A filter change keeps the old rows on screen until the new ones
        // land, instead of blanking the table for a second.
        placeholderData: keepPreviousData,
    });

    // A read, not a write: nothing is queued and nothing says «готово» — the
    // browser's own download is the result, and a refusal (413 past 92 days
    // or the row cap) is said under the button.
    const download = useMutation({
        mutationFn: () => directorApi.downloadWarehouse(dateFrom, dateTo, filters.warehouseId),
    });
    const excelReason =
        dateFrom === '' || dateTo === ''
            ? 'Оберіть період'
            : badPeriod
              ? 'Початок періоду пізніше за кінець — виправте одну з дат.'
              : null;

    const edit = (set: (value: string) => void) => (value: string) => {
        set(value);
        download.reset();
    };

    const rows = moves.data?.rows ?? [];
    const total = moves.data?.total ?? 0;

    return (
        <div className="flex flex-col gap-4">
            <fieldset className="m-0 flex min-w-0 flex-col gap-3 border-0 p-0">
                <legend className="sr-only">Фільтри рухів</legend>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                    <Select
                        label="Склад"
                        selectSize="sm"
                        value={warehouseId}
                        onChange={(e) => edit(setWarehouseId)(e.target.value)}
                        options={[
                            { value: '', label: 'Усі склади' },
                            ...warehouses.map((w) => ({
                                value: String(w.id),
                                label: w.is_active ? w.name : `${w.name} (вимкнено)`,
                            })),
                        ]}
                    />
                    <Select
                        label="Матеріал"
                        selectSize="sm"
                        value={materialId}
                        onChange={(e) => setMaterialId(e.target.value)}
                        options={[
                            { value: '', label: 'Усі матеріали' },
                            ...materials.map((m) => ({ value: String(m.id), label: m.name })),
                        ]}
                    />
                    <Select
                        label="Тип"
                        selectSize="sm"
                        value={txType}
                        onChange={(e) => setTxType(e.target.value)}
                        options={TYPES}
                    />
                </div>
                <div className="flex flex-wrap items-center gap-2">
                    <div className="flex items-center gap-2 whitespace-nowrap">
                        <span className="text-sm text-ink-muted">від</span>
                        <div className="w-40">
                            <Input
                                type="date"
                                inputSize="sm"
                                aria-label="Період від"
                                value={dateFrom}
                                max={dateTo || today}
                                onChange={(e) => edit(setDateFrom)(e.target.value)}
                            />
                        </div>
                    </div>
                    <div className="flex items-center gap-2 whitespace-nowrap">
                        <span className="text-sm text-ink-muted">до</span>
                        <div className="w-40">
                            <Input
                                type="date"
                                inputSize="sm"
                                aria-label="Період до"
                                value={dateTo}
                                min={dateFrom || undefined}
                                max={today}
                                onChange={(e) => edit(setDateTo)(e.target.value)}
                            />
                        </div>
                    </div>
                    <Button
                        variant="secondary"
                        size="sm"
                        className="sm:ml-auto"
                        isLoading={download.isPending}
                        disabled={excelReason !== null}
                        aria-describedby={excelReason ? 'warehouse-excel-reason' : undefined}
                        onClick={() => download.mutate()}
                    >
                        <FileSpreadsheet size={16} aria-hidden="true" />
                        Excel за період
                    </Button>
                </div>
                {excelReason && (
                    <p id="warehouse-excel-reason" className="m-0 text-sm text-ink-muted">
                        {excelReason}
                    </p>
                )}
                {excelReason === null && (materialId || txType) && (
                    <p className="m-0 text-sm text-ink-muted">
                        У файл потрапляють усі рухи періоду{warehouseId ? ' цього складу' : ''} —
                        фільтри матеріалу й типу файл не звужують.
                    </p>
                )}
                {download.isError && (
                    <p role="alert" className="m-0 text-sm text-danger">
                        {download.error.message}
                    </p>
                )}
                {moves.isError && (
                    <p role="alert" className="m-0 text-sm text-danger">
                        {moves.error.message}
                    </p>
                )}
                {moves.isPending && !badPeriod && (
                    <p className="m-0 text-sm text-ink-muted">Завантажуємо рухи…</p>
                )}
                {moves.data && (
                    <p className="m-0 text-sm text-ink-muted">
                        {`Показано ${rows.length} з ${total} за ${formatFullDate(moves.data.dateFrom)} – ${formatFullDate(moves.data.dateTo)}`}
                        {total > rows.length && ' — звузьте період або завантажте Excel'}
                    </p>
                )}
            </fieldset>

            {moves.isSuccess && rows.length === 0 ? (
                <p className="m-0 rounded-lg border border-dashed border-line-strong p-6 text-center text-sm text-ink-muted">
                    За цей період рухів немає.
                </p>
            ) : (
                rows.length > 0 && (
                    // «Р-27i»: the kept rows of the last filter are dimmed
                    // until the new ones land.
                    <div
                        className={`overflow-x-auto rounded-lg border border-line ${
                            moves.isPlaceholderData ? 'is-stale' : ''
                        }`}
                        aria-busy={moves.isPlaceholderData || undefined}
                    >
                        <table className="w-full min-w-[880px] border-collapse text-sm">
                            <thead className="bg-surface text-left text-xs text-ink-muted">
                                <tr>
                                    <th scope="col" className="px-3 py-2 font-semibold">
                                        Коли
                                    </th>
                                    <th scope="col" className="px-3 py-2 font-semibold">
                                        Тип
                                    </th>
                                    <th scope="col" className="px-3 py-2 font-semibold">
                                        Матеріал
                                    </th>
                                    <th scope="col" className="px-3 py-2 text-right font-semibold">
                                        Кількість
                                    </th>
                                    <th scope="col" className="px-3 py-2 font-semibold">
                                        Склад
                                    </th>
                                    <th scope="col" className="px-3 py-2 font-semibold">
                                        Хто записав
                                    </th>
                                    <th scope="col" className="px-3 py-2 font-semibold">
                                        Кому / від кого
                                    </th>
                                    <th scope="col" className="px-3 py-2 font-semibold">
                                        Коментар
                                    </th>
                                </tr>
                            </thead>
                            <tbody>
                                {rows.map((row) => (
                                    <tr key={row.id} className="border-t border-line align-top">
                                        <td className="whitespace-nowrap px-3 py-2 tnum text-ink-muted">
                                            {when(row.at)}
                                        </td>
                                        <td className="px-3 py-2 text-ink">{row.type_label}</td>
                                        <td className="px-3 py-2 font-semibold text-ink">
                                            {row.material.name}
                                        </td>
                                        <td
                                            className={`whitespace-nowrap px-3 py-2 text-right tnum ${row.amount < 0 ? 'text-danger' : 'text-ink'}`}
                                        >
                                            {signed(row)}
                                        </td>
                                        <td className="px-3 py-2 text-ink">{place(row)}</td>
                                        <td className="px-3 py-2 text-ink-muted">
                                            {row.actor.name}
                                        </td>
                                        <td className="px-3 py-2 text-ink-muted">
                                            {row.counterparty?.name ?? '—'}
                                        </td>
                                        <td className="px-3 py-2 text-ink-muted">
                                            {[
                                                row.comment,
                                                row.order_id !== null
                                                    ? `замовлення № ${row.order_id}`
                                                    : null,
                                                row.unit_serial
                                                    ? `виріб ${serialForPeople(row.unit_serial)}`
                                                    : null,
                                            ]
                                                .filter(Boolean)
                                                .join(' · ') || '—'}
                                        </td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                )
            )}
        </div>
    );
}
