import { describe, expect, it, vi, beforeEach } from 'vitest';
import { z } from 'zod';

import { validate, validateList } from './validate';

vi.mock('@sentry/react', () => ({
    captureMessage: vi.fn(),
}));

const Worker = z.object({
    id: z.number(),
    full_name: z.string(),
});

beforeEach(() => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
});

describe('validate', () => {
    it('returns the parsed data when the shape matches', () => {
        const result = validate(Worker, { id: 1, full_name: 'Петренко Іван' }, 'worker');
        expect(result).toEqual({ id: 1, full_name: 'Петренко Іван' });
    });

    it('does NOT throw when the backend returns something else', () => {
        // This is the module's central property, not a detail.
        //
        // getMaterials used to call schema.parse(), i.e. throw. And
        // useDirectorData turns query errors into an empty array -- so any
        // cosmetic field rename on the backend silently emptied the warehouse
        // screen mid-shift. Now a mismatch goes to the console and Sentry
        // while the data passes through.
        expect(() => validate(Worker, { id: 'не число', full_name: 5 }, 'worker')).not.toThrow();
    });

    it('passes the data through unchanged even when it fails validation', () => {
        const broken = { id: '7', full_name: null };
        expect(validate(Worker, broken, 'worker')).toBe(broken);
    });

    it('logs the field path, not just that something is wrong', () => {
        validate(Worker, { id: 'нi', full_name: 'Іван' }, 'worker');

        const [, issues] = vi.mocked(console.error).mock.calls[0]!;
        expect(String(issues)).toContain('id');
    });

    it('reports a contract mismatch to Sentry', async () => {
        const Sentry = await import('@sentry/react');
        validate(Worker, { id: 'нi' }, 'worker');
        expect(Sentry.captureMessage).toHaveBeenCalled();
    });
});

describe('validateList', () => {
    it('returns the items when the array is valid', () => {
        const rows = [
            { id: 1, full_name: 'А' },
            { id: 2, full_name: 'Б' },
        ];
        expect(validateList(Worker, rows, 'workers')).toEqual(rows);
    });

    it('returns an empty array when an object arrives instead of a list', () => {
        // Here an empty array is the correct answer: the caller is about to call
        // .map(), and an empty list beats a crashed render.
        expect(validateList(Worker, { data: [] }, 'workers')).toEqual([]);
    });

    it('does not drop rows where only some fields are malformed', () => {
        const rows = [
            { id: 1, full_name: 'А' },
            { id: 'два', full_name: 'Б' },
        ];
        expect(validateList(Worker, rows, 'workers')).toHaveLength(2);
    });

    it('survives null', () => {
        expect(validateList(Worker, null, 'workers')).toEqual([]);
    });
});
