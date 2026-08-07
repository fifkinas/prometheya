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
                                             isOpen, material, txType, amount, setAmount, comment, setComment,
                                             targetForemanId, setTargetForemanId, foremenList, isSubmitting, onClose, onSubmit
                                         }: WarehouseTxModalProps) {
    if (!material) return null;

    const isIncoming = txType === 'IN';

    return (
        <Modal
            isOpen={isOpen}
            onClose={onClose}
            size="sm"
            title={isIncoming ? '📥 Оприбуткування' : '📤 Видача зі складу'}
            description={material.name}
            // Колір рамки — єдина підказка про напрямок операції, і саме тому
            // вона тут: списати замість оприбуткувати означає зіпсувати залишок.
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
                    className="text-center text-2xl font-black"
                    autoFocus
                />

                {!isIncoming && (
                    <Select
                        label="Кому видаємо? (Telegram запит)"
                        selectSize="sm"
                        value={targetForemanId}
                        onChange={(e) => setTargetForemanId(e.target.value)}
                        // «Не обрано» — повноцінний варіант, а не placeholder:
                        // placeholder у примітиві disabled, тож комірник, який
                        // раз обрав бригадира, вже не зміг би повернутися до
                        // видачі без підтвердження, не закривши вікно.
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