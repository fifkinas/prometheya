import type { BadgeTone } from '@/components/ui';

/**
 * «Працює», «Звільнений», «Не пройшов стажування» — the screens' half of one
 * rule the server also holds.
 *
 * The owner, 11.09.2026: the archive should say why somebody is in it. The
 * reason is STORED on the person (`workers.archive_reason`, one of two codes)
 * and the status is DERIVED from it together with `archived_at`, so no screen
 * invents a fourth word and nothing has to keep two columns agreeing.
 *
 * `Backend/core/worker_status.py` holds the same three cases, and both sides
 * are pinned BY NAME — `workerStatus.test.ts` here, `test_worker_status.py`
 * there — so a change to one turns the other's test red in the same push.
 *
 * Not for the live roster: a hire entered for a future Monday waits in the
 * archive with no reason on them, so that payload carries neither column and
 * deliberately asks this nothing.
 */
export type WorkerStatus = 'working' | 'dismissed' | 'internship_failed';

/** The two codes the CHECK allows in `workers.archive_reason`. */
export type ArchiveReason = 'dismissed' | 'internship_failed';

/**
 * What the archive DOOR takes as `reason` («Ш-3»): a leaver, or a card typed
 * twice. `duplicate` is not a column value — the CHECK above does not know it
 * yet, so the server stores NULL and the journal line names the duplicate.
 * A failed trial period is never chosen in a card; it is the tablet's answer.
 */
export type ArchiveChoice = 'dismissed' | 'duplicate';

export const WORKER_STATUS_LABELS: Record<WorkerStatus, string> = {
    working: 'Працює',
    dismissed: 'Звільнений',
    internship_failed: 'Не пройшов стажування',
};

/**
 * The three colours, and why these three.
 *
 * «Працює» is the settled, ordinary state and reads green. «Звільнений» is
 * neutral rather than red: leaving is not a fault, and the archive is a list
 * of ordinary departures that would otherwise be a wall of alarm colour.
 * «Не пройшов стажування» is amber — the same tone this product gives every
 * state that is neither settled nor wrong, and the one thing a reader filters
 * this list for.
 */
export const WORKER_STATUS_TONE: Record<WorkerStatus, BadgeTone> = {
    working: 'success',
    dismissed: 'neutral',
    internship_failed: 'warning',
};

/**
 * What this person is, from the two fields that know.
 *
 * Three cases, in the order they are decided: no `archived_at` is «Працює»;
 * `internship_failed` is «Не пройшов стажування»; everything else — the code
 * `dismissed`, and equally a null on everybody archived before the column
 * existed — is «Звільнений». A missing reason is not a fourth state: the plant
 * knows those people left and not why, and inventing a word for that would put
 * a status on screen that no decision ever produced.
 */
export function statusOf(
    archivedAt: string | null | undefined,
    archiveReason: string | null | undefined,
): WorkerStatus {
    if (!archivedAt) return 'working';
    if (archiveReason === 'internship_failed') return 'internship_failed';
    return 'dismissed';
}

/** The same rule, as the word a badge prints. */
export function workerStatusLabel(
    archivedAt: string | null | undefined,
    archiveReason: string | null | undefined,
): string {
    return WORKER_STATUS_LABELS[statusOf(archivedAt, archiveReason)];
}
