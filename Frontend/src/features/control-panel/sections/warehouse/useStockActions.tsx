import { useMemo, useState, type ReactNode } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { directorApi, type Material, type StockMovement, type Warehouse } from '@/api/director.api';
import { directorKeys, orderKeys } from '@/api/queryKeys';
import { useToast } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';
import { compareWorkers } from '@/lib/roles';
import WarehouseTransferModal, {
    type TransferValues,
} from '@/TabletApp/components/modals/WarehouseTransferModal';
import WarehouseTxModal from '@/TabletApp/components/modals/WarehouseTxModal';

import { parseQuantity, usableWarehouses } from './stock';

export type StockAction = StockMovement | 'TRANSFER';

/** What the comment field starts with, so a plain receipt needs no typing. */
const DEFAULT_COMMENT: Record<StockMovement, string> = {
    IN: 'Прихід від постачальника',
    OUT: 'Ручна видача',
    RETURN: 'Повернення на склад',
};

interface Options {
    materials: Material[];
    /** Every warehouse the server listed; only the switched-on ones are offered. */
    warehouses: Warehouse[];
    /** MANAGE_WAREHOUSE: the people list is behind it, as every write is. */
    canWrite: boolean;
    /** Whatever else the screen must re-read after a movement (the panel's dashboard). */
    onMoved?: () => void;
}

/**
 * The four movements of «Склад» — «Прихід», «Видати», «Повернення»,
 * «Перемістити» — as one state machine both screens use: the director's
 * table and the storekeeper's cards at the shelf. Two copies of one form were
 * how a warehouse change used to land in one of them only.
 *
 * A refused write keeps its form open and says the server's sentence (which
 * names the shelf); a done one closes it, and the changed row is what says so
 * — there is no «Успішно» toast.
 */
export function useStockActions({ materials, warehouses, canWrite, onMoved }: Options) {
    const queryClient = useQueryClient();
    const toast = useToast();
    const usable = useMemo(() => usableWarehouses(warehouses), [warehouses]);

    const [open, setOpen] = useState<{
        action: StockAction;
        materialId: number;
        warehouseId: number;
        /** Re-mounts the transfer form, so each press starts from its own row. */
        press: number;
    } | null>(null);
    const [amount, setAmount] = useState('');
    const [comment, setComment] = useState('');
    const [warehouseId, setWarehouseId] = useState('');
    const [counterpartyId, setCounterpartyId] = useState('');
    const [orderId, setOrderId] = useState('');

    const people = useQuery({
        queryKey: directorKeys.warehousePeople(),
        queryFn: () => directorApi.getWarehousePeople(),
        enabled: canWrite && open !== null,
        staleTime: 5 * 60 * 1000,
        select: (rows) => [...rows].sort(compareWorkers),
    });

    const close = () => setOpen(null);

    /** Opens one movement on one material, on the warehouse it was pressed for. */
    const start = (material: Material, action: StockAction, onWarehouse?: number) => {
        const fallback = usable[0]?.id;
        const place = onWarehouse ?? fallback;
        if (place === undefined) {
            toast.error(
                'Немає жодного увімкненого складу - увімкніть або додайте склад на «Склади».',
            );
            return;
        }
        setOpen({ action, materialId: material.id, warehouseId: place, press: Date.now() });
        if (action !== 'TRANSFER') {
            setAmount('');
            setComment(DEFAULT_COMMENT[action]);
            setWarehouseId(String(place));
            setCounterpartyId('');
            setOrderId('');
        }
    };

    const refresh = (type: StockAction) => {
        void queryClient.invalidateQueries({ queryKey: directorKeys.warehouse() });
        void queryClient.invalidateQueries({ queryKey: directorKeys.materials() });
        // A receipt or a return may have turned an order green («У-6»).
        if (type === 'IN' || type === 'RETURN') {
            void queryClient.invalidateQueries({ queryKey: orderKeys.all });
        }
        onMoved?.();
    };

    const movement = useMutation({
        // «АУ-1»: pressed offline it is refused now. A paused movement went out
        // by itself later, on top of the one written again by hand.
        networkMode: 'always',
        mutationFn: (type: StockMovement) => {
            const quantity = parseQuantity(amount);
            // The button is greyed until both hold; if the state was torn down
            // between the tap and here, refuse loudly rather than post a broken row.
            if (open === null || quantity === null) throw new Error('Матеріал не обрано');
            return directorApi.addTransaction({
                materialId: open.materialId,
                amount: quantity,
                type,
                warehouseId: Number(warehouseId),
                comment,
                counterpartyId: counterpartyId ? Number(counterpartyId) : undefined,
                orderId: type === 'IN' && orderId ? Number(orderId) : undefined,
            });
        },
        onSuccess: (_answer, type) => {
            close();
            refresh(type);
        },
        // The backend writes the useful half of this sentence — a short shelf
        // is named with its balance — so it is said as it came.
        onError: (error: Error) => toast.error(error.message, 6000),
    });

    const transfer = useMutation({
        networkMode: 'always',
        mutationFn: (values: TransferValues) => directorApi.addTransfer(values),
        onSuccess: () => {
            close();
            refresh('TRANSFER');
        },
        onError: (error: Error) => toast.error(error.message, 6000),
    });

    const material = open ? (materials.find((m) => m.id === open.materialId) ?? null) : null;
    const movementType: StockMovement | null =
        open && open.action !== 'TRANSFER' ? open.action : null;

    const modals: ReactNode = (
        <>
            {movementType && (
                <WarehouseTxModal
                    isOpen
                    material={material}
                    txType={movementType}
                    amount={amount}
                    setAmount={setAmount}
                    comment={comment}
                    setComment={setComment}
                    warehouses={usable}
                    warehouseId={warehouseId}
                    setWarehouseId={setWarehouseId}
                    people={people.data ?? []}
                    peopleError={people.isError ? stationErrorText(people.error) : null}
                    counterpartyId={counterpartyId}
                    setCounterpartyId={setCounterpartyId}
                    orderId={orderId}
                    setOrderId={setOrderId}
                    isSubmitting={movement.isPending}
                    onClose={close}
                    onSubmit={() => movement.mutate(movementType)}
                />
            )}
            {open?.action === 'TRANSFER' && (
                <WarehouseTransferModal
                    key={open.press}
                    isOpen
                    materials={materials}
                    warehouses={usable}
                    initialMaterialId={open.materialId}
                    initialFromId={open.warehouseId}
                    isSubmitting={transfer.isPending}
                    onClose={close}
                    onSubmit={(values) => transfer.mutate(values)}
                />
            )}
        </>
    );

    return {
        start,
        modals,
        /** «Перемістити» needs somewhere to move to. */
        canTransfer: usable.length > 1,
        usableWarehouses: usable,
    };
}
