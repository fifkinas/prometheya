import { useQuery } from '@tanstack/react-query';
import { ArrowDownToLine, ArrowUpFromLine } from 'lucide-react';

import { Button, Input, Modal, Select } from '@/components/ui';

import type { StaffMember } from '@/api/admin.api';
import { directorApi, type ArrivalOrder, type Material } from '@/api/director.api';
import { orderKeys } from '@/api/queryKeys';
import { stationErrorText } from '@/features/stations/stationErrors';

/** «44,4 м» — the shortage in the material's own unit. */
function shortWords(value: number, unit: string): string {
    const number = value.toLocaleString('uk-UA', { maximumFractionDigits: 4 });
    return unit ? `${number} ${unit}` : number;
}

/**
 * The «До замовлення» options for one material: the orders short of it first
 * (with how much), then the rest in the server's order (due date first).
 */
function arrivalOptions(orders: ArrivalOrder[], material: Material) {
    const key = String(material.id);
    const short = orders.filter((order) => (order.short[key] ?? 0) > 0);
    const rest = orders.filter((order) => !((order.short[key] ?? 0) > 0));
    return [
        { value: '', label: 'Без замовлення' },
        ...[...short, ...rest].map((order) => {
            const missing = order.short[key] ?? 0;
            const head = `№ ${order.id} · ${order.customer || 'замовник не вказаний'}`;
            return {
                value: String(order.id),
                label:
                    missing > 0
                        ? `${head} — не вистачає ${shortWords(missing, material.unit)}`
                        : head,
            };
        }),
    ];
}

interface WarehouseTxModalProps {
    isOpen: boolean;
    material: Material | null;
    txType: 'IN' | 'OUT';
    amount: string;
    setAmount: (val: string) => void;
    comment: string;
    setComment: (val: string) => void;
    targetForemanId: string;
    setTargetForemanId: (val: string) => void;
    /** «До замовлення» on a receipt («У-6»); '' = booked to no order. */
    orderId: string;
    setOrderId: (val: string) => void;
    foremenList: StaffMember[];
    isSubmitting: boolean;
    onClose: () => void;
    onSubmit: () => void;
}

export default function WarehouseTxModal({
    isOpen,
    material,
    txType,
    amount,
    setAmount,
    comment,
    setComment,
    targetForemanId,
    setTargetForemanId,
    orderId,
    setOrderId,
    foremenList,
    isSubmitting,
    onClose,
    onSubmit,
}: WarehouseTxModalProps) {
    const isIncoming = txType === 'IN';
    // Read only while a receipt is open: an issue never carries an order.
    const orders = useQuery({
        queryKey: orderKeys.arrivals(),
        queryFn: directorApi.getArrivalOrders,
        enabled: isOpen && isIncoming && material !== null,
    });

    if (!material) return null;

    return (
        <Modal
            isOpen={isOpen}
            onClose={onClose}
            size="sm"
            title={
                <span className="inline-flex items-center gap-2">
                    {isIncoming ? (
                        <ArrowDownToLine size={16} aria-hidden="true" />
                    ) : (
                        <ArrowUpFromLine size={16} aria-hidden="true" />
                    )}
                    {isIncoming ? 'Оприбуткування' : 'Видача зі складу'}
                </span>
            }
            description={material.name}
            // The border colour is the only cue about the direction of the operation, which
            // is exactly why it is here: writing off instead of receiving corrupts the stock.
            className={`border-2 ${isIncoming ? 'border-success' : 'border-danger'}`}
            footer={
                <div className="flex w-full gap-3">
                    <Button variant="outline" size="lg" className="flex-1" onClick={onClose}>
                        Скасувати
                    </Button>
                    <Button
                        variant={isIncoming ? 'success' : 'danger'}
                        size="lg"
                        className="flex-1"
                        onClick={onSubmit}
                        disabled={!amount}
                        isLoading={isSubmitting}
                    >
                        Підтвердити
                    </Button>
                </div>
            }
        >
            <div className="flex flex-col gap-4">
                <Input
                    label="Кількість"
                    type="number"
                    inputMode="numeric"
                    value={amount}
                    onChange={(e) => setAmount(e.target.value)}
                    placeholder="Наприклад: 100"
                    className="text-center text-2xl font-semibold"
                    autoFocus
                />

                {!isIncoming && (
                    <Select
                        label="Кому видаємо? (Telegram запит)"
                        selectSize="sm"
                        value={targetForemanId}
                        onChange={(e) => setTargetForemanId(e.target.value)}
                        // "Не обрано" is a full option, not a placeholder:
                        // the primitive's placeholder is disabled, so a storekeeper who
                        // picked a foreman once could never get back to issuing
                        // without confirmation without closing the dialog.
                        options={[
                            { value: '', label: 'Не обрано (Без підтвердження)' },
                            ...foremenList.map((f) => ({ value: f.id, label: f.full_name })),
                        ]}
                    />
                )}

                {isIncoming && orders.isSuccess && orders.data.length > 0 && (
                    <Select
                        label="До замовлення (необов'язково)"
                        selectSize="sm"
                        value={orderId}
                        onChange={(e) => setOrderId(e.target.value)}
                        options={arrivalOptions(orders.data, material)}
                        hint="Прихід стане видно на сторінці замовлення, а нестача перерахується сама."
                    />
                )}
                {isIncoming && orders.isError && (
                    <p className="m-0 text-sm text-ink-muted">
                        Замовлення не завантажилися ({stationErrorText(orders.error)}) — прихід
                        можна оприбуткувати без замовлення.
                    </p>
                )}

                <Input
                    label="Коментар (необов'язково)"
                    inputSize="sm"
                    value={comment}
                    onChange={(e) => setComment(e.target.value)}
                    placeholder="Хто привіз / Кому видано…"
                />
            </div>
        </Modal>
    );
}
