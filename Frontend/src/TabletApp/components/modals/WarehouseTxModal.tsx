import { useQuery } from '@tanstack/react-query';
import { ArrowDownToLine, ArrowUpFromLine, Undo2 } from 'lucide-react';

import { Button, Input, Modal, Select } from '@/components/ui';

import {
    directorApi,
    type ArrivalOrder,
    type Material,
    type StockMovement,
    type Warehouse,
    type WarehousePerson,
} from '@/api/director.api';
import { orderKeys } from '@/api/queryKeys';
import { amount as quantityWords } from '@/features/control-panel/sections/orders/amount';
import { parseQuantity, shelfOf } from '@/features/control-panel/sections/warehouse/stock';
import { stationErrorText } from '@/features/stations/stationErrors';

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
                        ? `${head} - не вистачає ${quantityWords(missing, material.unit)}`
                        : head,
            };
        }),
    ];
}

/** What each movement is called and how it is drawn. */
const MOVEMENTS: Record<StockMovement, { title: string; incoming: boolean }> = {
    IN: { title: 'Прихід', incoming: true },
    OUT: { title: 'Видача зі складу', incoming: false },
    RETURN: { title: 'Повернення на склад', incoming: true },
};

interface WarehouseTxModalProps {
    isOpen: boolean;
    material: Material | null;
    txType: StockMovement;
    amount: string;
    setAmount: (val: string) => void;
    comment: string;
    setComment: (val: string) => void;
    /** The switched-on warehouses, the default first. */
    warehouses: Warehouse[];
    warehouseId: string;
    setWarehouseId: (val: string) => void;
    /** Who an issue or a return may name, already in «посада → прізвище» order. */
    people: WarehousePerson[];
    /** Why that list did not load (the server's sentence), or null while it did or still may. */
    peopleError: string | null;
    /** Who took it (an issue, optional) or who brought it back (a return, required). */
    counterpartyId: string;
    setCounterpartyId: (val: string) => void;
    /** «До замовлення» on a receipt («У-6»); '' = booked to no order. */
    orderId: string;
    setOrderId: (val: string) => void;
    isSubmitting: boolean;
    onClose: () => void;
    onSubmit: () => void;
}

/** «Прихід», «Видати», «Повернення» — one form for the three, on one warehouse. */
export default function WarehouseTxModal({
    isOpen,
    material,
    txType,
    amount,
    setAmount,
    comment,
    setComment,
    warehouses,
    warehouseId,
    setWarehouseId,
    people,
    peopleError,
    counterpartyId,
    setCounterpartyId,
    orderId,
    setOrderId,
    isSubmitting,
    onClose,
    onSubmit,
}: WarehouseTxModalProps) {
    const { title, incoming } = MOVEMENTS[txType];
    const isReceipt = txType === 'IN';
    // Read only while a receipt is open: an issue or a return never carries an order.
    const orders = useQuery({
        queryKey: orderKeys.arrivals(),
        queryFn: directorApi.getArrivalOrders,
        enabled: isOpen && isReceipt && material !== null,
    });

    if (!material) return null;

    const place = warehouses.find((w) => String(w.id) === warehouseId) ?? null;
    const quantity = parseQuantity(amount);
    // The list failed, so there is nobody to pick: the line says why and how
    // to get it back, rather than asking for a pick the empty list cannot give.
    const peopleFailed =
        peopleError === null
            ? null
            : `Список людей не завантажився (${peopleError.replace(/\.$/, '')}) - закрийте вікно й відкрийте знову`;
    // Said under the form while the button is greyed — never a button that
    // does nothing when pressed.
    const reason =
        place === null
            ? 'Оберіть склад'
            : quantity === null
              ? 'Вкажіть кількість, більшу за нуль'
              : txType === 'RETURN' && !counterpartyId
                ? (peopleFailed ?? 'Оберіть, хто повертає')
                : null;

    return (
        <Modal
            isOpen={isOpen}
            onClose={onClose}
            size="sm"
            title={
                <span className="inline-flex items-center gap-2">
                    {txType === 'IN' && <ArrowDownToLine size={16} aria-hidden="true" />}
                    {txType === 'OUT' && <ArrowUpFromLine size={16} aria-hidden="true" />}
                    {txType === 'RETURN' && <Undo2 size={16} aria-hidden="true" />}
                    {title}
                </span>
            }
            description={material.name}
            // The border colour is the only cue about the direction of the operation, which
            // is exactly why it is here: writing off instead of receiving corrupts the stock.
            className={`border-2 ${incoming ? 'border-success' : 'border-danger'}`}
            footer={
                <div className="flex w-full flex-col gap-2">
                    {reason && (
                        <p id="warehouse-tx-reason" className="m-0 text-sm text-ink-muted">
                            {reason}
                        </p>
                    )}
                    <div className="flex w-full gap-3">
                        <Button variant="outline" size="lg" className="flex-1" onClick={onClose}>
                            Скасувати
                        </Button>
                        <Button
                            variant={incoming ? 'success' : 'danger'}
                            size="lg"
                            className="flex-1"
                            onClick={onSubmit}
                            disabled={reason !== null}
                            aria-describedby={reason ? 'warehouse-tx-reason' : undefined}
                            isLoading={isSubmitting}
                        >
                            Підтвердити
                        </Button>
                    </div>
                </div>
            }
        >
            <div className="flex flex-col gap-4">
                {/* A picker of one is noise; the line still says where it goes. */}
                {warehouses.length > 1 ? (
                    <Select
                        label="Склад"
                        selectSize="sm"
                        value={warehouseId}
                        onChange={(e) => setWarehouseId(e.target.value)}
                        options={warehouses.map((w) => ({ value: String(w.id), label: w.name }))}
                        {...(place && {
                            hint: `Зараз на «${place.name}»: ${quantityWords(shelfOf(material, place.id), material.unit)}`,
                        })}
                    />
                ) : (
                    place && (
                        <p className="m-0 text-sm text-ink-muted">
                            Склад «{place.name}», зараз на ньому{' '}
                            {quantityWords(shelfOf(material, place.id), material.unit)}
                        </p>
                    )
                )}

                <Input
                    label={`Кількість, ${material.unit}`}
                    type="text"
                    inputMode="decimal"
                    value={amount}
                    onChange={(e) => setAmount(e.target.value)}
                    placeholder="Наприклад: 100"
                    className="text-center text-2xl font-semibold"
                    autoFocus
                />

                {txType === 'OUT' && (
                    <Select
                        label="Кому видаємо"
                        selectSize="sm"
                        value={counterpartyId}
                        onChange={(e) => setCounterpartyId(e.target.value)}
                        // «Не вказано» is a full option, not a placeholder: the
                        // primitive's placeholder is disabled, so a storekeeper
                        // who picked somebody once could never get back to an
                        // issue that names nobody without closing the dialog.
                        options={[
                            { value: '', label: 'Не вказано' },
                            ...people.map((p) => ({ value: String(p.id), label: p.full_name })),
                        ]}
                        hint="Якщо в людини підключений Telegram, їй прийде запит на підтвердження."
                    />
                )}
                {/* An issue may name nobody, so a failed list blocks nothing here. */}
                {txType === 'OUT' && peopleFailed && (
                    <p className="m-0 text-sm text-ink-muted">
                        {peopleFailed}, або запишіть видачу без людини.
                    </p>
                )}

                {txType === 'RETURN' && (
                    <Select
                        label="Хто повертає"
                        selectSize="sm"
                        value={counterpartyId}
                        onChange={(e) => setCounterpartyId(e.target.value)}
                        options={[
                            { value: '', label: 'Оберіть людину' },
                            ...people.map((p) => ({ value: String(p.id), label: p.full_name })),
                        ]}
                    />
                )}

                {isReceipt && orders.isSuccess && orders.data.length > 0 && (
                    <Select
                        label="До замовлення (необов'язково)"
                        selectSize="sm"
                        value={orderId}
                        onChange={(e) => setOrderId(e.target.value)}
                        options={arrivalOptions(orders.data, material)}
                        hint="Прихід стане видно на сторінці замовлення, а нестача перерахується сама."
                    />
                )}
                {isReceipt && orders.isError && (
                    <p className="m-0 text-sm text-ink-muted">
                        Замовлення не завантажилися ({stationErrorText(orders.error)}) - прихід
                        можна оприбуткувати без замовлення.
                    </p>
                )}

                <Input
                    label="Коментар (необов'язково)"
                    inputSize="sm"
                    value={comment}
                    onChange={(e) => setComment(e.target.value)}
                    placeholder={
                        txType === 'IN' ? 'Від кого прийшло, номер накладної' : 'Для чого, куди'
                    }
                />
            </div>
        </Modal>
    );
}
