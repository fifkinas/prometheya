import { Modal } from '@/components/ui';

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
    const bgClass = isOverwrite ? 'bg-danger' : 'bg-info';

    const close = () => setModalConfig({ show: false, type: null });

    return (
        <Modal
            isOpen={modalConfig.show}
            onClose={close}
            size="sm"
            className={`max-w-[400px] border-2 ${isOverwrite ? 'border-danger' : 'border-info'}`}
        >
            <div className="text-center">
                <div
                    className={`mb-2.5 text-[4.5rem] font-black drop-shadow-xl ${colorClass}`}
                    aria-hidden="true"
                >
                    ?
                </div>

                <h2
                    className={`${colorClass} m-0 mb-4 text-3xl font-black uppercase tracking-wide`}
                >
                    Підтвердження
                </h2>

                <p className="mb-8 text-lg leading-relaxed text-ink-muted">
                    {isOverwrite
                        ? 'Ви впевнені, що хочете ПЕРЕЗАПИСАТИ вже збережену зміну?'
                        : 'Ви впевнені, що хочете закрити зміну та відправити звіт керівництву?'}
                </p>

                <div className="flex flex-col gap-4">
                    <button
                        type="button"
                        onClick={() => {
                            close();
                            executeCloseShift();
                        }}
                        className={`rounded-2xl border-none p-4 ${bgClass} cursor-pointer text-lg font-black uppercase text-ink transition-transform focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent active:scale-95`}
                    >
                        Так, відправити
                    </button>

                    <button
                        type="button"
                        onClick={close}
                        className="cursor-pointer rounded-2xl border-none bg-surface-hover p-4 text-lg font-black uppercase text-ink transition-colors hover:bg-line-strong focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                    >
                        Ні, скасувати
                    </button>
                </div>
            </div>
        </Modal>
    );
}
