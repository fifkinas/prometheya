import { useState, useCallback, useEffect, useRef } from 'react';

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

    // The three-second countdown that closes the result screen. It used to be
    // fire-and-forget, so a second print started inside those three seconds
    // had its modal shut by the FIRST print's timer, and a worker who closed
    // the page in between got a setState on an unmounted component.
    const dismissTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

    const scheduleDismiss = useCallback((run: () => void) => {
        if (dismissTimerRef.current) clearTimeout(dismissTimerRef.current);
        dismissTimerRef.current = setTimeout(() => {
            dismissTimerRef.current = null;
            run();
        }, 3000);
    }, []);

    useEffect(
        () => () => {
            if (dismissTimerRef.current) clearTimeout(dismissTimerRef.current);
        },
        [],
    );

    const resetAndClose = useCallback(() => {
        if (dismissTimerRef.current) {
            clearTimeout(dismissTimerRef.current);
            dismissTimerRef.current = null;
        }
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
            scheduleDismiss(resetAndClose);
        } catch (err) {
            // ApiError already carries the backend's Ukrainian `detail`; a
            // network failure carries the connection message. Either way the
            // worker sees a sentence, not a status code.
            setPrintResultMsg(err instanceof Error ? err.message : 'Помилка друку');
            setPrintStep('RESULT');
            scheduleDismiss(() => setPrintStep('ROLE'));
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
