import { useState } from 'react';
import { ArrowRightLeft } from 'lucide-react';

import { Button, Input, Modal, Select } from '@/components/ui';
import type { Material, Warehouse } from '@/api/director.api';
import { amount as quantityWords } from '@/features/control-panel/sections/orders/amount';
import { parseQuantity, shelfOf } from '@/features/control-panel/sections/warehouse/stock';

export interface TransferValues {
    materialId: number;
    fromWarehouseId: number;
    toWarehouseId: number;
    amount: number;
}

interface WarehouseTransferModalProps {
    isOpen: boolean;
    materials: Material[];
    /** The switched-on warehouses, the default first. */
    warehouses: Warehouse[];
    /** The row «Перемістити» was pressed on, and the warehouse it was pressed for. */
    initialMaterialId: number;
    initialFromId: number;
    isSubmitting: boolean;
    onClose: () => void;
    onSubmit: (values: TransferValues) => void;
}

/**
 * «Перемістити»: four fields — from, to, material, amount — and nothing else.
 *
 * Mounted afresh for every press (the parent keys it), so its own state starts
 * from the row it was opened on. Both shelves move or neither; the server's
 * refusal names the source shelf («Недостатньо на «Склад 1»: …»), and the hint
 * under «Звідки» says the same number before anybody presses.
 */
export default function WarehouseTransferModal({
    isOpen,
    materials,
    warehouses,
    initialMaterialId,
    initialFromId,
    isSubmitting,
    onClose,
    onSubmit,
}: WarehouseTransferModalProps) {
    const [materialId, setMaterialId] = useState(String(initialMaterialId));
    const [fromId, setFromId] = useState(String(initialFromId));
    const [toId, setToId] = useState(() => {
        const other = warehouses.find((w) => w.id !== initialFromId);
        return other ? String(other.id) : '';
    });
    const [amount, setAmount] = useState('');

    const material = materials.find((m) => String(m.id) === materialId) ?? null;
    const source = warehouses.find((w) => String(w.id) === fromId) ?? null;
    const quantity = parseQuantity(amount);
    const reason =
        material === null
            ? 'Оберіть матеріал'
            : source === null || !toId
              ? 'Оберіть, звідки і куди'
              : fromId === toId
                ? 'Склад «звідки» і склад «куди» мають бути різними'
                : quantity === null
                  ? 'Вкажіть кількість, більшу за нуль'
                  : null;

    const submit = () => {
        if (reason !== null || material === null || quantity === null) return;
        onSubmit({
            materialId: material.id,
            fromWarehouseId: Number(fromId),
            toWarehouseId: Number(toId),
            amount: quantity,
        });
    };

    const places = warehouses.map((w) => ({ value: String(w.id), label: w.name }));

    return (
        <Modal
            isOpen={isOpen}
            onClose={onClose}
            size="sm"
            title={
                <span className="inline-flex items-center gap-2">
                    <ArrowRightLeft size={16} aria-hidden="true" />
                    Переміщення між складами
                </span>
            }
            footer={
                <div className="flex w-full flex-col gap-2">
                    {reason && (
                        <p id="warehouse-transfer-reason" className="m-0 text-sm text-ink-muted">
                            {reason}
                        </p>
                    )}
                    <div className="flex w-full gap-3">
                        <Button variant="outline" size="lg" className="flex-1" onClick={onClose}>
                            Скасувати
                        </Button>
                        <Button
                            variant="primary"
                            size="lg"
                            className="flex-1"
                            onClick={submit}
                            disabled={reason !== null}
                            aria-describedby={reason ? 'warehouse-transfer-reason' : undefined}
                            isLoading={isSubmitting}
                        >
                            Перемістити
                        </Button>
                    </div>
                </div>
            }
        >
            <div className="flex flex-col gap-4">
                <Select
                    label="Звідки"
                    selectSize="sm"
                    value={fromId}
                    onChange={(e) => setFromId(e.target.value)}
                    options={places}
                    {...(material &&
                        source && {
                            hint: `Там зараз ${quantityWords(shelfOf(material, source.id), material.unit)}`,
                        })}
                />
                <Select
                    label="Куди"
                    selectSize="sm"
                    value={toId}
                    onChange={(e) => setToId(e.target.value)}
                    options={places}
                />
                <Select
                    label="Матеріал"
                    selectSize="sm"
                    value={materialId}
                    onChange={(e) => setMaterialId(e.target.value)}
                    options={materials.map((m) => ({ value: String(m.id), label: m.name }))}
                />
                <Input
                    label={material ? `Кількість, ${material.unit}` : 'Кількість'}
                    type="text"
                    inputMode="decimal"
                    value={amount}
                    onChange={(e) => setAmount(e.target.value)}
                    placeholder="Наприклад: 10"
                    className="text-center text-2xl font-semibold"
                />
            </div>
        </Modal>
    );
}
