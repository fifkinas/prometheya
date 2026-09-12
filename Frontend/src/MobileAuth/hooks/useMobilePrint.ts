import { useState, useCallback, useEffect, useRef } from 'react';

import { staffApi, type PrintRole } from '@/api/staff.api';

export type PrintStep = 'ROLE' | 'AMOUNT' | 'PRINTING' | 'RESULT';

/**
 * One print run, decided in full before the request leaves.
 *
 * The self path fills these four from the modal's own steps, one screen each,
 * and reads them back out of state when the last screen is answered. The
 * cabinet's «Друк за працівника» («Л-1») has all four on one screen before the
 * dialog opens, so it hands them over together: a `setState` and a read of the
 * same state on the next line are two different values, and three of the four
 * would go out stale.
 */
export interface PrintJob {
    targetWorkerCode: string;
    printRole: PrintRole;
    amount: number;
    startFrom: number;
}

/** A job plus whose labels these are, for the dialog's title. */
export interface PrintForTarget extends PrintJob {
    targetName: string;
}

export function useMobilePrint(onSuccess: () => void) {
    const [isPrintModalOpen, setIsPrintModalOpen] = useState(false);
    const [printStep, setPrintStep] = useState<PrintStep>('ROLE');
    const [printRole, setPrintRole] = useState<PrintRole | null>(null);
    const [printAmount, setPrintAmount] = useState<string>('1');
    const [printStartFrom, setPrintStartFrom] = useState<string>('1');
    const [printResultMsg, setPrintResultMsg] = useState('');
    const [targetWorkerCode, setTargetWorkerCode] = useState<string | null>(null);
    const [targetWorkerName, setTargetWorkerName] = useState<string | null>(null);
    /**
     * Did the last attempt come back refused?
     *
     * The result screen shows the server's sentence either way, and the two
     * are not the same screen: a success closes itself, a refusal waits to be
     * read. The button under it is named for which of the two this is.
     */
    const [printFailed, setPrintFailed] = useState(false);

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
        setTargetWorkerName(null);
        setPrintFailed(false);
    }, []);

    const executePrint = async (job?: PrintJob) => {
        const role = job?.printRole ?? printRole;
        if (!role) return;

        // A job decides all four; without one they are what the modal's steps
        // left in state, and the target is whoever was set before it opened.
        const target = job ? job.targetWorkerCode : targetWorkerCode;
        const amount = job ? job.amount : parseInt(printAmount, 10) || 1;
        const startFrom = job ? job.startFrom : parseInt(printStartFrom, 10) || 1;

        setPrintFailed(false);
        setPrintStep('PRINTING');
        try {
            const data = await staffApi.printWorkerLabels(target, role, amount, startFrom);

            setPrintResultMsg(data.message || 'Надруковано!');
            setPrintStep('RESULT');
            onSuccess();
            scheduleDismiss(resetAndClose);
        } catch (err) {
            // ApiError already carries the backend's Ukrainian `detail`; a
            // network failure carries the connection message. Either way the
            // worker sees a sentence, not a status code.
            setPrintResultMsg(err instanceof Error ? err.message : 'Помилка друку');
            setPrintFailed(true);
            setPrintStep('RESULT');

            if (target) {
                // Printing for somebody else is refused over rights or over
                // whose roster that person is on, and a number pad repairs
                // neither — so the sentence stays until it is read, instead of
                // being replaced three seconds later by a screen that invites
                // the same refusal again. The run is dropped with it: nothing
                // was sent, and a second attempt starts where the first did.
                setPrintAmount('1');
                setPrintStartFrom('1');
                return;
            }
            scheduleDismiss(() => setPrintStep('ROLE'));
        }
    };

    /**
     * Print for somebody else, with every answer already given.
     *
     * Opens the dialog straight at «Друк» — the role and the run were chosen
     * on the screen that called this, so the two steps in front of them would
     * be two screens asking what has just been answered.
     */
    const printFor = (target: PrintForTarget) => {
        setTargetWorkerCode(target.targetWorkerCode);
        setTargetWorkerName(target.targetName);
        setPrintRole(target.printRole);
        setPrintAmount(String(target.amount));
        setPrintStartFrom(String(target.startFrom));
        setIsPrintModalOpen(true);
        void executePrint({
            targetWorkerCode: target.targetWorkerCode,
            printRole: target.printRole,
            amount: target.amount,
            startFrom: target.startFrom,
        });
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
        printFailed,
        targetWorkerCode,
        setTargetWorkerCode,
        targetWorkerName,
        setTargetWorkerName,
        executePrint,
        printFor,
        resetAndClose,
    };
}
