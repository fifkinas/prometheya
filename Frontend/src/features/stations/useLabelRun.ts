import { useEffect, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { productionApi, type LabelRunView } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { answerForScan, RUN_PRINTING } from '@/features/production/labelRun';
import { stationErrorText } from './stationErrors';

/** How often a printing run is asked again (D3): a label takes about a second. */
export const RUN_POLL_MS = 1_000;

/**
 * The routes a card follows its run through. The wall names its table on
 * every call (the kiosk cookie is the whole plant's); the phone's own binding
 * is its table, so nothing about a table travels from it.
 */
export interface LabelRunTransport {
    /** The cache's name for this screen's reads — see `productionKeys.labelRun`. */
    where: string;
    get: (runId: number) => Promise<LabelRunView>;
    stop: (runId: number) => Promise<LabelRunView>;
    resume: (runId: number, answer: boolean | null) => Promise<LabelRunView>;
    close: (runId: number, answer: boolean | null) => Promise<LabelRunView>;
}

export function stationRunTransport(code: string): LabelRunTransport {
    return {
        where: `station:${code}`,
        get: (runId) => productionApi.getLabelRun(runId, code),
        stop: (runId) => productionApi.stopLabelRun(runId, code),
        resume: (runId, answer) => productionApi.continueLabelRun(runId, code, answer),
        close: (runId, answer) => productionApi.closeLabelRun(runId, code, answer),
    };
}

export const MY_TABLE_RUN_TRANSPORT: LabelRunTransport = {
    where: 'my-table',
    get: (runId) => productionApi.getMyTableLabelRun(runId),
    stop: (runId) => productionApi.stopMyTableRun(runId),
    resume: (runId, answer) => productionApi.continueMyTableRun(runId, answer),
    close: (runId, answer) => productionApi.closeMyTableRun(runId, answer),
};

export type RunAction = 'stop' | 'resume' | 'close';

export interface LabelRunControl {
    run: LabelRunView | null;
    /** The last read failed; `run` is the one before it. */
    readError: string | null;
    /** The person's answer to the uncertain label, or null while unanswered. */
    answer: boolean | null;
    setAnswer: (answer: boolean | null) => void;
    stop: () => void;
    resume: () => void;
    close: () => void;
    /** The press on its way, so its button holds and the others wait. */
    pending: RunAction | null;
    /** The server's refusal of the last press, in its own words. */
    error: string | null;
    /**
     * A scan while the run is stopped: true when it answered the question
     * (the card took it, as «Брак» does), false when it is an ordinary scan.
     */
    takeScan: (serial: string) => boolean;
}

/**
 * Follow one unit run (D3) and decide it when it stops (D6).
 *
 * The run is read again every second while it prints and not at all once it
 * has stopped or finished — the next change there is a person's press, and
 * its answer is written into the cache. A press the server refused changes
 * nothing on the card but the line that says why (invariant 29): the answer
 * stays, the buttons stay, the run is still the run the server holds.
 *
 * `seed` is a view already in hand (the table's open run, the print's own
 * answer), so the card draws at once instead of waiting a second for its
 * first read. `onDecided` runs after every accepted press, and when a read
 * finds the run no longer printing — it finished or stopped on its own — since
 * that changes the table's labels as much as a press does.
 */
export function useLabelRun(
    transport: LabelRunTransport,
    runId: number | null,
    seed?: LabelRunView | null,
    onDecided?: () => void,
): LabelRunControl {
    const queryClient = useQueryClient();
    const key = productionKeys.labelRun(transport.where, runId ?? 0);
    const query = useQuery({
        queryKey: key,
        // `enabled` keeps a null id from ever being asked for.
        queryFn: () => transport.get(runId ?? 0),
        enabled: runId !== null,
        initialData: seed?.run_id === runId ? (seed ?? undefined) : undefined,
        refetchInterval: (q) => (q.state.data?.state === RUN_PRINTING ? RUN_POLL_MS : false),
    });
    const run = runId === null ? null : (query.data ?? null);

    // The poll that sees a run leave «printing» is the moment its labels are
    // all on the server: the screen's «Передрукувати» list was read while it
    // printed and would otherwise show part of the run for half a minute.
    const decided = useRef(onDecided);
    useEffect(() => {
        decided.current = onDecided;
    });
    const state = run?.state ?? null;
    const seen = useRef({ runId, state });
    useEffect(() => {
        const before = seen.current;
        seen.current = { runId, state };
        if (
            before.runId === runId &&
            before.state === RUN_PRINTING &&
            state !== null &&
            state !== RUN_PRINTING
        ) {
            decided.current?.();
        }
    }, [runId, state]);

    // The answer belongs to one uncertain label: a later stop on another
    // label asks afresh, and a stale «так» never travels with it.
    const [answered, setAnswered] = useState<{ serial: string; value: boolean } | null>(null);
    const answer =
        run !== null && answered !== null && answered.serial === run.uncertain
            ? answered.value
            : null;
    const press = useMutation({
        networkMode: 'always',
        mutationFn: ({ action, answer: sent }: { action: RunAction; answer: boolean | null }) => {
            const id = runId ?? 0;
            if (action === 'stop') return transport.stop(id);
            if (action === 'resume') return transport.resume(id, sent);
            return transport.close(id, sent);
        },
        onSuccess: (view) => {
            queryClient.setQueryData(productionKeys.labelRun(transport.where, view.run_id), view);
            onDecided?.();
        },
    });

    // A new answer is a new attempt: the refusal of the old one goes.
    const record = (value: boolean | null) => {
        if (press.isError) press.reset();
        setAnswered(
            value === null || run?.uncertain == null ? null : { serial: run.uncertain, value },
        );
    };

    const act = (action: RunAction) => {
        if (runId === null || press.isPending) return;
        press.mutate({ action, answer: action === 'stop' ? null : answer });
    };

    return {
        run,
        readError: query.isError ? stationErrorText(query.error) : null,
        answer,
        setAnswer: record,
        stop: () => act('stop'),
        resume: () => act('resume'),
        close: () => act('close'),
        pending: press.isPending ? press.variables.action : null,
        error: press.isError ? stationErrorText(press.error) : null,
        takeScan: (serial) => {
            if (run === null) return false;
            const value = answerForScan(run, serial);
            if (value === null) return false;
            record(value);
            return true;
        },
    };
}
