import { describe, expect, it } from 'vitest';

import {
    employmentAfterPost,
    employmentFilePart,
    isTraineePost,
    orderedFilters,
    periodButtonLabel,
    traineePostHint,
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
            'Посада стажерська — оформлення підставлено як «Стажер». Змініть, якщо на папері інакше.',
        );
    });

    it('names the filed value when the two disagree, and says that is allowed', () => {
        expect(traineePostHint(true, 'official', false)).toBe(
            'Посада стажерська, а оформлення — «Офіційно». Це дозволено.',
        );
        expect(traineePostHint(true, 'unofficial', false)).toBe(
            'Посада стажерська, а оформлення — «Неофіційно». Це дозволено.',
        );
    });

    it('says nothing when there is nothing to say', () => {
        // A trainee filed as a trainee by a person, not by the form.
        expect(traineePostHint(true, 'trainee', false)).toBeNull();
        expect(traineePostHint(true, null, false)).toBeNull();
        expect(traineePostHint(false, 'official', false)).toBeNull();
    });
});
