import { describe, expect, it } from 'vitest';

import { statusOf, workerStatusLabel } from './workerStatus';

/**
 * The screens' half of a rule the server also holds.
 *
 * Every case below is named for the one in `Backend/tests/test_worker_status.py`
 * that asserts the same thing about `core/worker_status.py`: «К-N16» keeps the
 * rule in two languages, and two copies of a rule drift unless something fails
 * when they do. The three Ukrainian words are asserted verbatim here and there,
 * so a change to either side turns the other's test red in the same push.
 */
describe('statusOf', () => {
    it('calls somebody who is not archived «Працює»', () => {
        expect(statusOf(null, null)).toBe('working');
        expect(workerStatusLabel(null, null)).toBe('Працює');
        // `undefined` is what a payload that never carried the field sends,
        // and it means the same thing as an explicit null here.
        expect(workerStatusLabel(undefined, undefined)).toBe('Працює');
    });

    it('calls a failed trial «Не пройшов стажування»', () => {
        const archived = '2026-09-12T08:30:00+03:00';

        expect(statusOf(archived, 'internship_failed')).toBe('internship_failed');
        expect(workerStatusLabel(archived, 'internship_failed')).toBe('Не пройшов стажування');
    });

    it('calls a card typed twice «Дубль реєстрації»', () => {
        const archived = '2026-10-16T14:00:00+03:00';

        expect(statusOf(archived, 'duplicate')).toBe('duplicate');
        expect(workerStatusLabel(archived, 'duplicate')).toBe('Дубль реєстрації');
    });

    it('calls every other archived person «Звільнений»', () => {
        const archived = '2026-09-12T08:30:00+03:00';

        expect(workerStatusLabel(archived, 'dismissed')).toBe('Звільнений');
        // A null reason is everybody archived before the column existed. The
        // plant knows they left and not why, so it says the plain word rather
        // than inventing a fourth state for «нічого не записали».
        expect(workerStatusLabel(archived, null)).toBe('Звільнений');
    });

    it('reads the reason only when the person is actually archived', () => {
        // The pair is guarded by `ck_workers_archive_reason_archived`, so this
        // row cannot exist in the database — but the rule must not depend on
        // that: a screen holding a stale reason after a restore has to say
        // «Працює», not print the reason of an archive that has been undone.
        expect(workerStatusLabel(null, 'internship_failed')).toBe('Працює');
    });
});
