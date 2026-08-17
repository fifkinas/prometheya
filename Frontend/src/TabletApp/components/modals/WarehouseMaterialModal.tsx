import { Button, Input, Modal } from '@/components/ui';

interface WarehouseMaterialModalProps {
    isOpen: boolean;
    isCreate: boolean;
    editName: string;
    setEditName: (val: string) => void;
    editUnit: string;
    setEditUnit: (val: string) => void;
    isSubmitting: boolean;
    onClose: () => void;
    onSubmit: () => void;
}

export default function WarehouseMaterialModal({
    isOpen,
    isCreate,
    editName,
    setEditName,
    editUnit,
    setEditUnit,
    isSubmitting,
    onClose,
    onSubmit,
}: WarehouseMaterialModalProps) {
    return (
        <Modal
            isOpen={isOpen}
            onClose={onClose}
            title={isCreate ? 'Новий матеріал' : 'Редагувати матеріал'}
            size="sm"
            className="max-w-[400px] border-2 border-info"
            footer={
                <div className="flex w-full gap-3">
                    <Button variant="outline" size="lg" className="flex-1" onClick={onClose}>
                        Скасувати
                    </Button>
                    <Button
                        size="lg"
                        className="flex-[2]"
                        onClick={onSubmit}
                        isLoading={isSubmitting}
                    >
                        Зберегти
                    </Button>
                </div>
            }
        >
            <div className="flex flex-col gap-4">
                <Input
                    label="Назва (напр. Нікель 0.15)"
                    value={editName}
                    onChange={(e) => setEditName(e.target.value)}
                    autoFocus
                />
                <Input
                    label="Одиниці (шт, кг, м)"
                    value={editUnit}
                    onChange={(e) => setEditUnit(e.target.value)}
                />
            </div>
        </Modal>
    );
}
