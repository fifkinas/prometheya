import { ArrowDownToLine, ArrowUpFromLine } from 'lucide-react';

import { Button, Input, Modal, Select } from '@/components/ui';

import type { StaffMember } from '@/api/admin.api';
import type { Material } from '@/api/director.api';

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
    foremenList,
    isSubmitting,
    onClose,
    onSubmit,
}: WarehouseTxModalProps) {
    if (!material) return null;

    const isIncoming = txType === 'IN';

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

                <Input
                    label="Коментар (необов'язково)"
                    inputSize="sm"
                    value={comment}
                    onChange={(e) => setComment(e.target.value)}
                    placeholder="Хто привіз / Кому видано..."
                />
            </div>
        </Modal>
    );
}
