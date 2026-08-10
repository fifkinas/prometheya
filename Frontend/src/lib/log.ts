/* eslint-disable no-console -- the one module allowed to talk to the console */
import * as Sentry from '@sentry/react';

/**
 * The frontend's logger (ledger A-15).
 *
 * Straight console.* calls were scattered over the tree, several in Ukrainian
 * — developer-facing text is English by policy — and none of them reached
 * anyone: nobody reads a wall kiosk's console. The rules here:
 *
 *  - debug/info/warn print in dev builds only;
 *  - error prints in dev AND goes to Sentry, so a production failure is seen
 *    the same evening rather than never.
 *
 * Call sites that already report to Sentry themselves (api/validate.ts, the
 * offline-sync queue) use warn — reporting twice would double the noise.
 */
const DEV = import.meta.env.DEV;

export const log = {
    debug: (...args: unknown[]): void => {
        if (DEV) console.debug(...args);
    },
    info: (...args: unknown[]): void => {
        if (DEV) console.info(...args);
    },
    warn: (...args: unknown[]): void => {
        if (DEV) console.warn(...args);
    },
    /** Prints in dev and always reports to Sentry. */
    error: (message: string, error?: unknown, extra?: Record<string, unknown>): void => {
        if (DEV) console.error(message, error ?? '', extra ?? '');
        Sentry.captureException(error instanceof Error ? error : new Error(message), {
            extra: { message, ...extra },
        });
    },
};
