import { useState, useCallback } from 'react';

import { staffApi, type PrintRole } from '@/api/staff.api';

export type PrintStep = 'ROLE' | 'AMOUNT' | 'PRINTING' | 'RESULT';

export function useMobilePrint(onSuccess: () => void) {
    const [isPrintModalOpen, setIsPrintModalOpen] = useState(false);
    const [printStep, setPrintStep] = useState<PrintStep>('ROLE');
    const [printRole, setPrintRole] = useState<PrintRole | null>(null);
    const [printAmount, setPrintAmount] = useState<string>('1');
    const [printStartFrom, setPrintStartFrom] = useState<string>('1');
    const [printResultMsg, setPrintResultMsg] = useState('');
    const [targetWorkerCode, setTargetWorkerCode] = useState<string | null>(null);

    const resetAndClose = useCallback(() => {
        setIsPrintModalOpen(false);
        setPrintStep('ROLE');
        setPrintAmount('1');
        setPrintStartFrom('1');
        setTargetWorkerCode(null);
    }, []);

    const executePrint = async () => {
        if (!printRole) return;

        setPrintStep('PRINTING');
        try {
            const data = await staffApi.printWorkerLabels(
                targetWorkerCode,
                printRole,
                parseInt(printAmount, 10) || 1,
                parseInt(printStartFrom, 10) || 1,
            );

            setPrintResultMsg(data.message || 'Надруковано!');
            setPrintStep('RESULT');
            onSuccess();
            setTimeout(resetAndClose, 3000);
        } catch (err) {
            // ApiError already carries the backend's Ukrainian `detail`; a
            // network failure carries the connection message. Either way the
            // worker sees a sentence, not a status code.
            setPrintResultMsg(err instanceof Error ? err.message : 'Помилка друку');
            setPrintStep('RESULT');
            setTimeout(() => setPrintStep('ROLE'), 3000);
        }
    };

    return {
        isPrintModalOpen,
        setIsPrintModalOpen,
        printStep,
        setPrintStep,
        printRole,
        setPrintRole,
        printAmount,
        setPrintAmount,
        printStartFrom,
        setPrintStartFrom,
        printResultMsg,
        targetWorkerCode,
        setTargetWorkerCode,
        executePrint,
        resetAndClose,
    };
}
