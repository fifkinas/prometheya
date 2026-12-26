import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';

import type { LabelRunView } from '@/api/production.api';
import {
    rangeAfter,
    rangeLabels,
    tapRange,
    type ReprintRange,
} from '@/features/production/labelRun';
import { stationErrorText } from './stationErrors';

export interface ReprintPick {
    /** The picker is drawn instead of the card's body. */
    open: boolean;
    toggle: () => void;
    /**
     * Open the picker on run `forRunId` (this run when left out): a screen
     * about to follow another run opens its picker before it arrives.
     */
    show: (forRunId?: number) => void;
    range: ReprintRange | null;
    tap: (serial: string) => void;
    /** «Відсканувати останню цілу» is waiting for the scan. */
    scanArmed: boolean;
    armScan: () => void;
    /** A scan while armed: true when the picker took it. */
    takeScan: (serial: string) => boolean;
    /** What the scan could not do, said on the picker. */
    note: string | null;
    /** How many labels «Надрукувати вибрані ще раз» would print. */
    count: number;
    print: () => void;
    pending: boolean;
    /** The server's refusal, in its words (invariant 29). */
    error: string | null;
}

/**
 * «Вийшли не всі» («ДР-4», P-166 D7) for one run, on the wall, the phone and
 * the panel alike.
 *
 * The choice is held here and belongs to one run: following another run
 * clears it. The print is a run of its own; `onStarted` gets that new run as
 * the server answered it, and the screen follows it as it follows any. A
 * refusal changes nothing but the line that says why — the choice stays.
 */
export function useReprintPick(
    run: LabelRunView | null,
    send: (runId: number, first: string, last: string) => Promise<LabelRunView>,
    onStarted: (view: LabelRunView) => void,
): ReprintPick {
    const runId = run?.run_id ?? null;
    const [state, setState] = useState<{
        runId: number | null;
        open: boolean;
        range: ReprintRange | null;
        armed: boolean;
        note: string | null;
    }>({ runId: null, open: false, range: null, armed: false, note: null });
    // Another run on screen is another choice: the old one never travels.
    const mine = state.runId === runId ? state : null;
    const press = useMutation({
        networkMode: 'always',
        mutationFn: (vars: { runId: number; range: ReprintRange }) =>
            send(vars.runId, vars.range.first, vars.range.last),
        onSuccess: (view) => {
            setState({ runId: null, open: false, range: null, armed: false, note: null });
            onStarted(view);
        },
    });

    const put = (next: Partial<typeof state>) => {
        if (press.isError) press.reset();
        setState({
            runId,
            open: mine?.open ?? false,
            range: mine?.range ?? null,
            armed: mine?.armed ?? false,
            note: null,
            ...next,
        });
    };
    const range = mine?.range ?? null;
    const count = run === null ? 0 : rangeLabels(run, range).length;

    return {
        open: (mine?.open ?? false) && run !== null,
        toggle: () =>
            mine?.open ? put({ open: false, range: null, armed: false }) : put({ open: true }),
        show: (forRunId) => {
            if (press.isError) press.reset();
            setState({
                runId: forRunId ?? runId,
                open: true,
                range: null,
                armed: false,
                note: null,
            });
        },
        range,
        tap: (serial) => put({ range: tapRange(range, serial), armed: false }),
        scanArmed: mine?.armed ?? false,
        armScan: () => put({ armed: !(mine?.armed ?? false) }),
        takeScan: (serial) => {
            if (run === null || !mine?.open || !mine.armed) return false;
            const after = rangeAfter(run, serial);
            if (after.range === null) put({ armed: false, note: after.problem });
            else put({ armed: false, range: after.range });
            return true;
        },
        note: mine?.note ?? null,
        count,
        print: () => {
            if (runId === null || range === null || count === 0 || press.isPending) return;
            press.mutate({ runId, range });
        },
        pending: press.isPending,
        error: press.isError ? stationErrorText(press.error) : null,
    };
}
