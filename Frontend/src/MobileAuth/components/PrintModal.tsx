import React from 'react';

import { Button, Input, Modal, Spinner } from '@/components/ui';
import type { PrintStep } from '@/MobileAuth/hooks/useMobilePrint';

interface PrintModalProps {
    printStep: PrintStep;
    setPrintStep: React.Dispatch<React.SetStateAction<PrintStep>>;
    setPrintRole: React.Dispatch<React.SetStateAction<'welder' | 'solderer' | null>>;
    printAmount: string;
    setPrintAmount: React.Dispatch<React.SetStateAction<string>>;
    printStartFrom: string;
    setPrintStartFrom: React.Dispatch<React.SetStateAction<string>>;
    printResultMsg: string;
    /**
     * Whose labels these are, or null when they are the reader's own.
     *
     * Every title on the dialog names the person («Л-1»). A senior printing
     * for his welder answers «Хто ви сьогодні?» about a man who is not on the
     * phone, and a run of fifty stickers in the wrong series is what the
     * misreading costs.
     */
    targetName?: string | null;
    /** Did the last attempt come back refused? Names the button under it. */
    printFailed?: boolean;
    onPrint: () => void;
    onClose: () => void;
}

/**
 * Label printing from a phone.
 *
 * This used to be a hand-rolled portal with an inline-styled backdrop and a
 * body full of classes that existed nowhere (role-btn, circle-btn,
 * amount-input-mobile, print-confirm-btn) — so the dialog appeared as plain
 * unstyled text over a dark sheet, with no way to close it from the keyboard.
 * Now it is the shared Modal: focus trap, Escape, focus restore included.
 */

const clamp = (raw: string): string => {
    const digits = raw.replace(/\D/g, '');
    if (!digits) return '';
    return String(Math.min(1000, Math.max(1, parseInt(digits, 10))));
};

export function PrintModal({
    printStep,
    setPrintStep,
    setPrintRole,
    printAmount,
    setPrintAmount,
    printStartFrom,
    setPrintStartFrom,
    printResultMsg,
    targetName = null,
    printFailed = false,
    onPrint,
    onClose,
}: PrintModalProps) {
    const busy = printStep === 'PRINTING';

    const titles: Record<PrintStep, string> = targetName
        ? {
              ROLE: `Яку етикетку друкуємо для ${targetName}?`,
              AMOUNT: `Скільки етикеток для ${targetName}?`,
              PRINTING: `Друк для ${targetName}`,
              RESULT: `Друк для ${targetName}`,
          }
        : {
              ROLE: 'Хто ви сьогодні?',
              AMOUNT: 'Параметри друку',
              PRINTING: 'Друк',
              RESULT: 'Готово',
          };

    return (
        <Modal
            isOpen
            onClose={onClose}
            title={titles[printStep]}
            size="sm"
            // While the printer is running, closing the dialog would leave the
            // worker with no idea whether the labels came out.
            dismissible={!busy}
        >
            {printStep === 'ROLE' && (
                <div className="flex flex-col gap-3">
                    <Button
                        size="xl"
                        onClick={() => {
                            setPrintRole('solderer');
                            setPrintStep('AMOUNT');
                        }}
                    >
                        Паяльник
                    </Button>
                    <Button
                        size="xl"
                        variant="secondary"
                        onClick={() => {
                            setPrintRole('welder');
                            setPrintStep('AMOUNT');
                        }}
                    >
                        Зварник
                    </Button>
                    <Button variant="ghost" size="sm" onClick={onClose}>
                        Скасувати
                    </Button>
                </div>
            )}

            {printStep === 'AMOUNT' && (
                <form
                    onSubmit={(e) => {
                        e.preventDefault();
                        onPrint();
                    }}
                    className="flex flex-col gap-4"
                >
                    {/* The steppers hold their 44px; the field between them is
                        what gives. An <input> carries an intrinsic width from
                        its `size` attribute, so without the min-w-0 wrapper it
                        refused to shrink and pushed «+» off the dialog. */}
                    <div className="flex items-end gap-2 sm:gap-3">
                        <Button
                            type="button"
                            variant="secondary"
                            size="icon"
                            className="shrink-0"
                            aria-label="Зменшити кількість"
                            onClick={() =>
                                setPrintAmount((a) => clamp(String((parseInt(a) || 1) - 1)) || '1')
                            }
                        >
                            −
                        </Button>
                        <div className="min-w-0 flex-1">
                            <Input
                                label="Кількість наліпок"
                                type="tel"
                                inputMode="numeric"
                                inputSize="lg"
                                className="text-center"
                                value={printAmount}
                                onChange={(e) => setPrintAmount(e.target.value.replace(/\D/g, ''))}
                                onBlur={() => setPrintAmount(clamp(printAmount) || '1')}
                                autoFocus
                            />
                        </div>
                        <Button
                            type="button"
                            variant="secondary"
                            size="icon"
                            className="shrink-0"
                            aria-label="Збільшити кількість"
                            onClick={() =>
                                setPrintAmount((a) => clamp(String((parseInt(a) || 0) + 1)) || '1')
                            }
                        >
                            +
                        </Button>
                    </div>

                    <Input
                        label="Почати з номера"
                        type="tel"
                        inputMode="numeric"
                        value={printStartFrom}
                        onChange={(e) => setPrintStartFrom(e.target.value.replace(/\D/g, ''))}
                        onBlur={() => setPrintStartFrom(clamp(printStartFrom) || '1')}
                        hint="Наскрізна нумерація етикеток"
                    />

                    <Button type="submit" size="lg">
                        Надрукувати
                    </Button>
                    <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => setPrintStep('ROLE')}
                    >
                        Назад
                    </Button>
                </form>
            )}

            {busy && (
                <div className="flex flex-col items-center gap-4 py-6">
                    <Spinner size="lg" label="Друк" />
                    <p className="text-base font-semibold text-ink-muted">Відправка на принтер…</p>
                </div>
            )}

            {printStep === 'RESULT' && (
                <div className="flex flex-col items-center gap-4 py-6 text-center">
                    <p
                        className={`text-lg font-semibold ${printFailed ? 'text-danger' : 'text-ink'}`}
                    >
                        {printResultMsg}
                    </p>
                    {/* A refusal is read and acknowledged; a success has
                        already closed itself by the time anybody reaches for
                        this. The label says which of the two happened. */}
                    <Button
                        variant={printFailed ? 'secondary' : 'ghost'}
                        size={printFailed ? 'lg' : 'sm'}
                        onClick={onClose}
                    >
                        {printFailed ? 'Зрозуміло' : 'Закрити'}
                    </Button>
                </div>
            )}
        </Modal>
    );
}
