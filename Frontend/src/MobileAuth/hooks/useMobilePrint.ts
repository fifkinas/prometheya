import { useState, useCallback } from 'react';

const PRINT_API_BASE = '/api/v1/print';

export type PrintStep = 'ROLE' | 'AMOUNT' | 'PRINTING' | 'RESULT';

export function useMobilePrint(workerNumber: string, onSuccess: () => void) {
    const [isPrintModalOpen, setIsPrintModalOpen] = useState(false);
    const [printStep, setPrintStep] = useState<PrintStep>('ROLE');
    const [printRole, setPrintRole] = useState<'welder' | 'solderer' | null>(null);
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
        setPrintStep('PRINTING');
        try {
            const response = await fetch(`${PRINT_API_BASE}/mobile`, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json'
                },
                credentials: 'include', // 🔥 IDOR исправлен. Бекенд проверяет сессию по кукам.
                body: JSON.stringify({
                    role: printRole,
                    amount: parseInt(printAmount, 10) || 1,
                    start_from: parseInt(printStartFrom, 10) || 1,
                    target_worker_code: targetWorkerCode,
                })
            });

            const data = await response.json();

            if (response.ok) {
                setPrintResultMsg(data.message || 'Надруковано!');
                setPrintStep('RESULT');

                onSuccess();

                setTimeout(() => {
                    resetAndClose();
                }, 3000);
            } else {
                setPrintResultMsg(data.detail || 'Помилка доступу');
                setPrintStep('RESULT');
                setTimeout(() => setPrintStep('ROLE'), 3000);
            }
        } catch (err) {
            setPrintResultMsg("Помилка з'єднання");
            setPrintStep('RESULT');
            setTimeout(() => setPrintStep('ROLE'), 3000);
        }
    };

    return {
        isPrintModalOpen, setIsPrintModalOpen,
        printStep, setPrintStep,
        printRole, setPrintRole,
        printAmount, setPrintAmount,
        printStartFrom, setPrintStartFrom,
        printResultMsg, targetWorkerCode, setTargetWorkerCode,
        executePrint, resetAndClose
    };
}