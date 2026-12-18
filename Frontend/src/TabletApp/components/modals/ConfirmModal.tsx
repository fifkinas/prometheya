import { Button, Modal } from '@/components/ui';
import type { ShiftModalConfig } from '@/store/useForemanStore';

interface ConfirmModalProps {
    modalConfig: ShiftModalConfig;
    setModalConfig: (config: ShiftModalConfig) => void;
    executeCloseShift: () => void;
    /** Puts «Моя явка» on screen — the repair the refusal names. */
    goToAttendance: () => void;
}

export default function ConfirmModal({
    modalConfig,
    setModalConfig,
    executeCloseShift,
    goToAttendance,
}: ConfirmModalProps) {
    const isOverwrite = modalConfig.type === 'overwrite';
    const isSelfUnmarked = modalConfig.type === 'self-unmarked';

    const close = () => setModalConfig({ show: false, type: null });

    // Three states, two of them a question and one a refusal. Warning colours
    // for the refusal rather than danger red: nothing has gone wrong and
    // nothing is being destroyed — a line is missing and the panel says which.
    //
    // Spelled out rather than composed from the state: Tailwind reads the
    // source for whole class names, and `border-${accent}` is a class it would
    // never emit — the modal would come out with no border at all.
    const borderClass = isSelfUnmarked
        ? 'border-warning'
        : isOverwrite
          ? 'border-danger'
          : 'border-info';
    const titleClass = isSelfUnmarked ? 'text-warning' : isOverwrite ? 'text-danger' : 'text-info';

    return (
        <Modal
            isOpen={modalConfig.show}
            onClose={close}
            size="sm"
            placement="bottom"
            className={`max-w-[400px] border-2 ${borderClass}`}
        >
            <div className="text-center">
                <h2 className={`${titleClass} m-0 mb-4 text-3xl font-semibold`}>
                    {isSelfUnmarked ? 'Ви не відмітили себе' : 'Підтвердження'}
                </h2>

                <p className="mb-8 text-lg leading-relaxed text-ink-muted">
                    {isSelfUnmarked
                        ? 'Ваша власна явка за сьогодні порожня. Відмітьте себе у блоці «Моя явка» ' +
                          'над списком бригади - і здайте зміну ще раз.'
                        : isOverwrite
                          ? 'Ви впевнені, що хочете перезаписати вже збережену зміну?'
                          : 'Ви впевнені, що хочете закрити зміну та відправити звіт керівництву?'}
                </p>

                <div className="flex flex-col gap-4">
                    {isSelfUnmarked ? (
                        // One button, because there is nothing to decide. It does
                        // the thing the sentence above asks for rather than
                        // merely acknowledging it.
                        <Button
                            variant="primary"
                            size="lg"
                            onClick={() => {
                                close();
                                goToAttendance();
                            }}
                        >
                            Перейти до «Моєї явки»
                        </Button>
                    ) : (
                        <>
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
                        </>
                    )}
                </div>
            </div>
        </Modal>
    );
}
