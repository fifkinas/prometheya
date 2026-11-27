import { useEffect, useSyncExternalStore, type Dispatch, type SetStateAction } from 'react';

import type { StationFeedback } from './LastScanFeedback';
import { isStuck } from './outboxWords';
import {
    onOutboxAnswer,
    outboxState,
    startOutboxFlusher,
    subscribeOutbox,
    type OutboxRow,
    type OutboxState,
} from './scanOutbox';

/**
 * The station screen's side of the scan outbox («СК-20»): what it holds, the
 * page's one flusher, and the amber line that turns into the server's answer.
 */

/** What this device still holds, and since when the server has not answered. */
export function useOutbox(): OutboxState {
    return useSyncExternalStore(subscribeOutbox, outboxState, outboxState);
}

/** Runs the page's one flusher while the station screen is up. */
export function useOutboxFlusher(): void {
    useEffect(() => startOutboxFlusher(), []);
}

/** The amber line of a scan kept on this device. */
export function queuedFeedback(row: OutboxRow, at = Date.now()): StationFeedback {
    return {
        kind: 'queued',
        clientId: row.client_id,
        serial: row.serial,
        at,
        waiting:
            row.chain_attempts !== undefined
                ? { attempts: row.chain_attempts ?? row.attempts, stuck: isStuck(row) }
                : null,
    };
}

/** «Р-27p»: the printer's test label read — the server's sentence, in the neutral look. */
export function diagnosticFeedback(
    serial: string,
    detail: string,
    at = Date.now(),
): StationFeedback {
    return { kind: 'diagnostic', serial, message: detail, at };
}

/**
 * Turns the amber line into the flush's answer for that very scan: green with
 * the two times, red with the server's sentence, or the chain rule's wait.
 * A line that already shows another scan is left alone — the outbox list
 * under the tile says what became of the earlier ones.
 */
export function useOutboxAnswers(setFeedback: Dispatch<SetStateAction<StationFeedback | null>>) {
    useEffect(
        () =>
            onOutboxAnswer((answer) => {
                setFeedback((shown) => {
                    if (shown?.kind !== 'queued' || shown.clientId !== answer.row.client_id) {
                        return shown;
                    }
                    const at = Date.now();
                    switch (answer.kind) {
                        case 'sent':
                            return {
                                kind: 'result',
                                result: answer.result,
                                at,
                                delivered: { sentAt: answer.sentAt },
                            };
                        case 'diagnostic':
                            // «Р-27p»: the printer's test label, kept and sent later.
                            return {
                                kind: 'diagnostic',
                                serial: answer.row.serial,
                                message: answer.detail,
                                at,
                            };
                        case 'refused':
                            return {
                                kind: 'refusal',
                                serial: answer.row.serial,
                                message: answer.message,
                                at,
                            };
                        case 'waiting':
                            // The same line, re-worded: its `at` is kept, so
                            // it is not heard again as a new answer.
                            return queuedFeedback(answer.row, shown.at);
                    }
                });
            }),
        [setFeedback],
    );
}
