import * as Sentry from '@sentry/react';
import { z } from 'zod';

import { log } from '@/lib/log';

/**
 * Runtime shape checking for API responses — in report-only mode.
 *
 * Every payload on this frontend used to be `any`, so a renamed backend field
 * showed up as `undefined` deep inside a component: a blank cell, a NaN, a
 * count of zero. Nothing threw, so nobody found out.
 *
 * The obvious fix is `schema.parse()`, and `director.api.ts` did exactly that
 * for materials. It is the wrong trade here. A single unexpected field would
 * throw inside the query function, and the caller in `useDirectorData`
 * swallows failures into empty arrays — so a cosmetic contract drift would
 * silently empty the warehouse screen during a shift. Strict parsing turns a
 * small backend change into a shop-floor outage.
 *
 * So validation *reports* instead of *rejecting*: mismatches go to the console
 * and to Sentry with the exact field paths, and the payload is passed through
 * untouched. The screen keeps rendering whatever the server actually sent,
 * which is no worse than the `any` it had before, and now the drift is visible
 * the same evening rather than at payroll time.
 *
 * The schemas still pay for themselves at build time: `z.infer` is what
 * replaced `any[]` in the dashboard types.
 */
export function validate<S extends z.ZodType>(schema: S, data: unknown, label: string): z.infer<S> {
    const result = schema.safeParse(data);

    if (result.success) return result.data;

    const issues = result.error.issues
        .slice(0, 8)
        .map((issue) => `${issue.path.join('.') || '(root)'}: ${issue.message}`);

    log.warn(`[API contract] ${label} does not match the expected shape:`, issues, data);
    Sentry.captureMessage(`API contract mismatch: ${label}`, {
        level: 'warning',
        extra: { issues },
    });

    return data as z.infer<S>;
}

/**
 * Same idea for list endpoints, which is most of them.
 *
 * The whole list is checked in one pass rather than item by item, so a
 * systematically wrong payload produces a single Sentry event with the
 * offending indexes in the issue paths — not one event per worker.
 *
 * The non-array case is the exception that does get replaced: `data.map(...)`
 * on an object throws inside render and takes the screen down, and there is
 * nothing sensible to render through. An empty list at least keeps the rest of
 * the dashboard alive.
 */
export function validateList<S extends z.ZodType>(
    schema: S,
    data: unknown,
    label: string,
): z.infer<S>[] {
    if (!Array.isArray(data)) {
        log.warn(`[API contract] ${label} expected a list, got:`, data);
        Sentry.captureMessage(`API contract mismatch: ${label} is not a list`, {
            level: 'warning',
        });
        return [];
    }

    return validate(z.array(schema), data, label);
}

/**
 * Thrown by `validateStrict` when a payload is not the shape this bundle reads.
 *
 * A screen that catches it knows the answer came from another version of the
 * site — the bundle in the tab is older or newer than the server — and says so,
 * rather than printing a field it cannot find.
 */
export class ContractMismatchError extends Error {
    constructor(label: string) {
        super(`API contract mismatch: ${label}`);
        this.name = 'ContractMismatchError';
    }
}

/**
 * The strict variant, for a screen that cannot render a foreign shape.
 *
 * `validate` above passes a mismatched payload through, and for most screens
 * that is right. It is wrong for a card that reads nested fields of every
 * entry: on 16.10.2026 ≈ 12:20 the «Зберігання даних» card, opened before a
 * deploy and refetched after it, read `bounds.shift_days.min` out of the new
 * one-field payload and took the whole panel down. A card that opts in here
 * gets an error its query can hold instead — reported the same way, then
 * thrown — and draws its own «іншої версії сайту» state.
 */
export function validateStrict<S extends z.ZodType>(
    schema: S,
    data: unknown,
    label: string,
): z.infer<S> {
    const result = schema.safeParse(data);
    if (result.success) return result.data;
    validate(schema, data, label);
    throw new ContractMismatchError(label);
}
