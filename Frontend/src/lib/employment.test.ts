import { describe, expect, it } from 'vitest';

import {
    EMPLOYMENT_SINCE_LABELS,
    employmentAfterPost,
    employmentFilePart,
    employmentHistoryLine,
    isTraineePost,
    orderedFilters,
    periodButtonLabel,
    sinceShiftHint,
    traineePostHint,
    undoneLine,
} from './employment';

/**
 * «Ж-9»: the four lists' names, file tails and the period button, matching
 * what the server writes (`services/employment_exports.py`).
 */
describe('employment filters', () => {
    it('keeps the card order whatever the ticking order', () => {
        expect(orderedFilters(['none', 'trainee', 'official'])).toEqual([
            'official',
            'trainee',
            'none',
        ]);
    });

    it('names the file tail as the server does', () => {
        expect(employmentFilePart(['trainee', 'official'])).toBe('офіційні_стажери');
        expect(employmentFilePart(['none'])).toBe('без_оформлення');
        expect(employmentFilePart(['none', 'trainee', 'unofficial', 'official'])).toBe(
            'за_оформленням',
        );
    });

    it('names the period button after the file it gives', () => {
        expect(periodButtonLabel([])).toBe('Явка і виробіток за період');
        expect(periodButtonLabel(['trainee', 'official'])).toBe(
            'Явка за період: офіційні + стажери',
        );
        expect(periodButtonLabel(['official', 'unofficial', 'trainee', 'none'])).toBe(
            'Явка за період: за оформленням',
        );
    });
});

/**
 * The trainee-post suggestion (owner, 11.09.2026) is one rule shared by three
 * screens, so the rule itself is pinned here and the screens only prove they
 * call it. It is a suggestion, never a join: `docs/database.md` keeps the two
 * office columns independent.
 */
describe('isTraineePost', () => {
    const posts = [
        { value: 'solderer' },
        { value: 'trainee_solderer', is_trainee: true },
        { value: 'welder', is_trainee: false },
    ];

    it('answers from the dictionary flag, not from the name', () => {
        expect(isTraineePost(posts, 'trainee_solderer')).toBe(true);
        expect(isTraineePost(posts, 'welder')).toBe(false);
    });

    it('treats a missing flag or a missing dictionary as «no suggestion»', () => {
        expect(isTraineePost(posts, 'solderer')).toBe(false);
        expect(isTraineePost(undefined, 'trainee_solderer')).toBe(false);
        expect(isTraineePost(posts, '')).toBe(false);
    });
});

describe('employmentAfterPost', () => {
    it('fills an empty field with «Стажер» when the post is a trainee one', () => {
        expect(employmentAfterPost(true, null, false)).toEqual({
            kind: 'trainee',
            suggested: true,
        });
    });

    it('never overwrites a field somebody has answered', () => {
        expect(employmentAfterPost(true, 'official', false)).toEqual({
            kind: 'official',
            suggested: false,
        });
        expect(employmentAfterPost(true, 'trainee', false)).toEqual({
            kind: 'trainee',
            suggested: false,
        });
    });

    it('withdraws its own suggestion when an ordinary post replaces the trainee one', () => {
        expect(employmentAfterPost(false, 'trainee', true)).toEqual({
            kind: null,
            suggested: false,
        });
    });

    it('keeps its suggestion across a move between two trainee posts', () => {
        expect(employmentAfterPost(true, 'trainee', true)).toEqual({
            kind: 'trainee',
            suggested: true,
        });
    });

    it('leaves an answered field alone on an ordinary post', () => {
        expect(employmentAfterPost(false, 'unofficial', false)).toEqual({
            kind: 'unofficial',
            suggested: false,
        });
    });
});

describe('traineePostHint', () => {
    it('says the form filled the field in, and how to undo it', () => {
        expect(traineePostHint(true, 'trainee', true)).toBe(
            'Посада стажерська - оформлення підставлено як «Стажер». Змініть, якщо на папері інакше.',
        );
    });

    it('names the filed value when the two disagree, and says that is allowed', () => {
        expect(traineePostHint(true, 'official', false)).toBe(
            'Посада стажерська, а оформлення - «Офіційно». Це дозволено.',
        );
        expect(traineePostHint(true, 'unofficial', false)).toBe(
            'Посада стажерська, а оформлення - «Неофіційно». Це дозволено.',
        );
    });

    it('says nothing when there is nothing to say', () => {
        // A trainee filed as a trainee by a person, not by the form.
        expect(traineePostHint(true, 'trainee', false)).toBeNull();
        expect(traineePostHint(true, null, false)).toBeNull();
        expect(traineePostHint(false, 'official', false)).toBeNull();
    });
});

/** «Ж-9» (P-154 B3): the card says what the base holds. */
describe('employmentHistoryLine', () => {
    it('names the kind, its day and the run before', () => {
        expect(
            employmentHistoryLine('official', '2026-10-07', {
                kind: 'unofficial',
                since: '2026-09-17',
            }),
        ).toBe('Офіційно з 07.10.2026 · до того Неофіційно з 17.09.2026');
    });

    it('has no «до того» for a first run, and no date for a run before the records', () => {
        expect(employmentHistoryLine('official', '2026-10-07', null)).toBe('Офіційно з 07.10.2026');
        expect(
            employmentHistoryLine('official', '2026-10-07', { kind: 'trainee', since: null }),
        ).toBe('Офіційно з 07.10.2026 · до того Стажер');
    });

    it('says «не вказано» for no kind, and nothing when there is nothing to say', () => {
        expect(employmentHistoryLine(null, null, { kind: 'official', since: '2026-10-01' })).toBe(
            'Не вказано · до того Офіційно з 01.10.2026',
        );
        expect(employmentHistoryLine(null, null, null)).toBeNull();
    });
});

describe('sinceShiftHint', () => {
    it('counts the days between the saved and the typed date, either way', () => {
        expect(sinceShiftHint('2026-11-06', '2026-10-07')).toBe(
            'Було з 06.11.2026 - стане з 07.10.2026: на 30 днів раніше',
        );
        expect(sinceShiftHint('2026-10-07', '2026-10-08')).toBe(
            'Було з 07.10.2026 - стане з 08.10.2026: на 1 день пізніше',
        );
        expect(sinceShiftHint('2026-10-07', '2026-10-10')).toBe(
            'Було з 07.10.2026 - стане з 10.10.2026: на 3 дні пізніше',
        );
    });

    it('is silent while the two agree or one is missing', () => {
        expect(sinceShiftHint('2026-10-07', '2026-10-07')).toBeNull();
        expect(sinceShiftHint(null, '2026-10-07')).toBeNull();
        expect(sinceShiftHint('2026-10-07', null)).toBeNull();
    });
});

describe('undoneLine', () => {
    it('names what holds again and since when', () => {
        expect(undoneLine('unofficial', '2026-09-17')).toBe(
            'Зміну скасовано: знову «Неофіційно» з 17.09.2026',
        );
        expect(undoneLine('trainee', null)).toBe('Зміну скасовано: знову «Стажер»');
        expect(undoneLine(null, null)).toBe('Зміну скасовано: знову «Не вказано»');
    });
});

/**
 * «Ж-11» (P-233 D1): the date beside «Оформлення» is named by the kind it
 * dates. «Діє з» said nothing about what starts, so the official date the
 * office asked for was on the card and nobody read it as one.
 */
describe('the label of the kind date', () => {
    it('names each kind its own way', () => {
        expect(EMPLOYMENT_SINCE_LABELS.official).toBe('Офіційно з');
        expect(EMPLOYMENT_SINCE_LABELS.unofficial).toBe('Неофіційно з');
        expect(EMPLOYMENT_SINCE_LABELS.trainee).toBe('Стажується з');
    });

    it('has a label for every kind and nothing for «не вказано»', () => {
        // No kind, no date: the card and the form draw no field then.
        expect(Object.keys(EMPLOYMENT_SINCE_LABELS).sort()).toEqual([
            'official',
            'trainee',
            'unofficial',
        ]);
    });
});
