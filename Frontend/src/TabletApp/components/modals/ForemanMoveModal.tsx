import { useState } from 'react';
import { ArrowUpFromLine, Undo2 } from 'lucide-react';

import { ApiError, NetworkError, NOT_SENT_OFFLINE } from '@/api/client';
import type { ForemanMaterial, ForemanMoveKind } from '@/api/foreman.api';
import { Button, Input, Modal, Select } from '@/components/ui';
import { amount as quantityWords } from '@/features/control-panel/sections/orders/amount';
import { parseQuantity } from '@/features/control-panel/sections/warehouse/stock';
import { useRecordWarehouseMoveMutation } from '@/features/foreman/api/foremanMutations';
import {
    useForemanMaterialsQuery,
    useForemanWarehousesQuery,
} from '@/features/foreman/api/foremanQueries';
import { stationErrorText } from '@/features/stations/stationErrors';

/**
 * The two movements, worded and drawn as the storekeeper's own form draws
 * them (`WarehouseTxModal`): the same icons, and the border colour for the
 * direction, because a take written as a return corrupts the stock twice over.
 */
const KINDS: Record<ForemanMoveKind, { title: string; action: string; outgoing: boolean }> = {
    take: { title: 'Взяв зі складу', action: 'Записати видачу', outgoing: true },
    return: { title: 'Повернув на склад', action: 'Записати повернення', outgoing: false },
};

/** The ledger keeps four places (`Numeric(18, 4)`); the server refuses a fifth. */
const MAX_PLACES = 4;
/** The server's limit on the note, enforced by the field so it is never hit. */
const MAX_NOTE = 500;
const NO_CONNECTION = "Немає зв'язку - перевірте «Мої рухи», перш ніж повторити";

/** The picker in the order a Ukrainian reader expects, not in the server's id order. */
function byName(materials: ForemanMaterial[]): ForemanMaterial[] {
    return [...materials].sort((a, b) => a.name.localeCompare(b.name, 'uk'));
}

/** Significant places after the comma: «1,250» has two. */
function placesOf(text: string): number {
    const fraction = text.trim().split(/[.,]/)[1] ?? '';
    return fraction.replace(/0+$/, '').length;
}

/**
 * Why the write did not happen, in one sentence.
 *
 * The server's own when it answered (the shelf's «Недостатньо на «…»», a
 * switched-off warehouse). Pressed with the phone itself offline, nothing has
 * left it, and the sentence says that («АУ-1»). Anything else means the answer
 * never came back — the write may still have happened, so the sentence sends
 * him to «Мої рухи», which the mutation reads again.
 * Nothing is queued: the form stays open, and sending it again within a
 * minute is safe because the server answers with the row it already wrote.
 */
function moveErrorText(error: unknown): string {
    if (error instanceof ApiError) return stationErrorText(error);
    const notSent = error instanceof NetworkError && error.message === NOT_SENT_OFFLINE;
    return notSent ? NOT_SENT_OFFLINE : NO_CONNECTION;
}

interface ForemanMoveModalProps {
    kind: ForemanMoveKind;
    onClose: () => void;
}

/** «Взяв зі складу» / «Повернув на склад» — one form for both («Ж-4b»). */
export default function ForemanMoveModal({ kind, onClose }: ForemanMoveModalProps) {
    const { title, action, outgoing } = KINDS[kind];
    const materials = useForemanMaterialsQuery();
    const warehouses = useForemanWarehousesQuery();
    const move = useRecordWarehouseMoveMutation();

    const [materialId, setMaterialId] = useState('');
    const [quantityText, setQuantityText] = useState('');
    const [warehouseId, setWarehouseId] = useState('');
    const [note, setNote] = useState('');
    const [failure, setFailure] = useState<string | null>(null);

    const options = byName(materials.data ?? []);
    const material = options.find((m) => String(m.id) === materialId) ?? null;
    const places = warehouses.data ?? [];
    // The server sends the default warehouse first, so it is what the form
    // opens on and what an untouched form writes to.
    const chosenWarehouse = warehouseId || (places[0] ? String(places[0].id) : '');
    const quantity = parseQuantity(quantityText);

    // Said under the form while the button is greyed — never a button that
    // does nothing when pressed.
    const reason = materials.isPending
        ? 'Завантажуємо список матеріалів…'
        : materials.isError
          ? `Матеріали не завантажилися (${stationErrorText(materials.error).replace(/\.$/, '')}) - закрийте вікно й відкрийте знову`
          : options.length === 0
            ? 'На складі ще немає жодного матеріалу - їх додає комірник'
            : material === null
              ? 'Оберіть матеріал'
              : quantity === null
                ? 'Вкажіть кількість, більшу за нуль'
                : placesOf(quantityText) > MAX_PLACES
                  ? 'Кількість - не більше чотирьох знаків після коми'
                  : null;

    const submit = () => {
        if (reason !== null || material === null || quantity === null) return;
        setFailure(null);
        const trimmed = note.trim();
        move.mutate(
            {
                kind,
                body: {
                    material_id: material.id,
                    quantity,
                    ...(chosenWarehouse && { warehouse_id: Number(chosenWarehouse) }),
                    ...(trimmed && { note: trimmed }),
                },
            },
            {
                // Closed only here: a refused write never looks done
                // (invariant 29). The new line on top of «Мої рухи» is the
                // confirmation — no «Успішно» toast.
                onSuccess: () => onClose(),
                onError: (error) => setFailure(moveErrorText(error)),
            },
        );
    };

    return (
        <Modal
            isOpen
            onClose={onClose}
            size="sm"
            title={
                <span className="inline-flex items-center gap-2">
                    {outgoing ? (
                        <ArrowUpFromLine size={16} aria-hidden="true" />
                    ) : (
                        <Undo2 size={16} aria-hidden="true" />
                    )}
                    {title}
                </span>
            }
            description="Комірник побачить запис в історії складу й підтвердить його в Telegram."
            className={`border-2 ${outgoing ? 'border-danger' : 'border-success'}`}
            footer={
                <div className="flex w-full flex-col gap-2">
                    {failure && (
                        <p role="alert" className="m-0 text-sm font-semibold text-danger">
                            {failure}
                        </p>
                    )}
                    {reason && (
                        <p id="foreman-move-reason" className="m-0 text-sm text-ink-muted">
                            {reason}
                        </p>
                    )}
                    <div className="flex w-full gap-3">
                        <Button variant="outline" size="lg" className="flex-1" onClick={onClose}>
                            Скасувати
                        </Button>
                        <Button
                            variant={outgoing ? 'danger' : 'success'}
                            size="lg"
                            className="flex-1"
                            onClick={submit}
                            disabled={reason !== null}
                            aria-describedby={reason ? 'foreman-move-reason' : undefined}
                            isLoading={move.isPending}
                        >
                            {action}
                        </Button>
                    </div>
                </div>
            }
        >
            <div className="flex flex-col gap-4">
                <Select
                    label="Матеріал"
                    selectSize="sm"
                    value={materialId}
                    onChange={(e) => setMaterialId(e.target.value)}
                    placeholder="Оберіть матеріал"
                    options={options.map((m) => ({
                        value: String(m.id),
                        label: m.unit ? `${m.name}, ${m.unit}` : m.name,
                    }))}
                    disabled={options.length === 0}
                />

                <Input
                    label={material?.unit ? `Кількість, ${material.unit}` : 'Кількість'}
                    type="text"
                    inputMode="decimal"
                    value={quantityText}
                    onChange={(e) => setQuantityText(e.target.value)}
                    placeholder="Наприклад: 2,5"
                    className="text-center text-2xl font-semibold"
                    // The number as it will be written, comma and unit included —
                    // the check that «2.5» and «2,5» were read the same way.
                    {...(quantity !== null &&
                        material !== null && {
                            hint: `Буде записано: ${quantityWords(quantity, material.unit)}`,
                        })}
                />

                {/* A picker of one is noise: with one warehouse the movement
                    simply goes to it. */}
                {places.length > 1 && (
                    <Select
                        label="Склад"
                        selectSize="sm"
                        value={chosenWarehouse}
                        onChange={(e) => setWarehouseId(e.target.value)}
                        options={places.map((w) => ({ value: String(w.id), label: w.name }))}
                    />
                )}
                {warehouses.isError && (
                    <p className="m-0 text-sm text-ink-muted">
                        Список складів не завантажився - запис піде на основний склад.
                    </p>
                )}

                <Input
                    label="Примітка (необов'язково)"
                    inputSize="sm"
                    value={note}
                    maxLength={MAX_NOTE}
                    onChange={(e) => setNote(e.target.value)}
                    placeholder={outgoing ? 'Для чого, на який стіл' : 'Чому повертаєте'}
                />
            </div>
        </Modal>
    );
}
