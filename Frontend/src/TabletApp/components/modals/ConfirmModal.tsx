import { Button, Modal } from '@/components/ui';

export interface ShiftModalConfig {
    show: boolean;
    /** 'overwrite' -- the shift was already submitted today, the data will be overwritten. */
    type: 'initial' | 'overwrite' | null;
}

interface ConfirmModalProps {
    modalConfig: ShiftModalConfig;
    setModalConfig: (config: ShiftModalConfig) => void;
    executeCloseShift: () => void;
}

export default function ConfirmModal({
    modalConfig,
    setModalConfig,
    executeCloseShift,
}: ConfirmModalProps) {
    const isOverwrite = modalConfig.type === 'overwrite';
    const colorClass = isOverwrite ? 'text-danger' : 'text-info';

    const close = () => setModalConfig({ show: false, type: null });

    return (
        <Modal
            isOpen={modalConfig.show}
            onClose={close}
            size="sm"
            placement="bottom"
            className={`max-w-[400px] border-2 ${isOverwrite ? 'border-danger' : 'border-info'}`}
        >
            <div className="text-center">
                <h2 className={`${colorClass} m-0 mb-4 text-3xl font-semibold`}>
                    Підтвердження
                </h2>

                <p className="mb-8 text-lg leading-relaxed text-ink-muted">
                    {isOverwrite
                        ? 'Ви впевнені, що хочете ПЕРЕЗАПИСАТИ вже збережену зміну?'
                        : 'Ви впевнені, що хочете закрити зміну та відправити звіт керівництву?'}
                </p>

                <div className="flex flex-col gap-4">
                    <Button
                        variant={isOverwrite ? 'danger' : 'primary'}
                        size="lg"
                        onClick={() => {
                            close();
                            executeCloseShift();
                        }}
                    >
                        Так, відправити
                    </Button>

                    <Button variant="secondary" size="lg" onClick={close}>
                        Ні, скасувати
                    </Button>
                </div>
            </div>
        </Modal>
    );
}
