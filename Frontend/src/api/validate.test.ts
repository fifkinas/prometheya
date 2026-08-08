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
    it('повертає розібрані дані, коли форма збігається', () => {
        const result = validate(Worker, { id: 1, full_name: 'Петренко Іван' }, 'worker');
        expect(result).toEqual({ id: 1, full_name: 'Петренко Іван' });
    });

    it('НЕ кидає виняток, коли бекенд віддав щось інше', () => {
        // This is the module's central property, not a detail.
        //
        // getMaterials used to call schema.parse(), i.e. throw. And
        // useDirectorData turns query errors into an empty array -- so any
        // cosmetic field rename on the backend silently emptied the warehouse
        // screen mid-shift. Now a mismatch goes to the console and Sentry
        // while the data passes through.
        expect(() => validate(Worker, { id: 'не число', full_name: 5 }, 'worker')).not.toThrow();
    });

    it('пропускає дані далі як є, навіть якщо вони не пройшли перевірку', () => {
        const broken = { id: '7', full_name: null };
        expect(validate(Worker, broken, 'worker')).toBe(broken);
    });

    it('пише в консоль назву поля, а не просто «щось не так»', () => {
        validate(Worker, { id: 'нi', full_name: 'Іван' }, 'worker');

        const [, issues] = vi.mocked(console.error).mock.calls[0];
        expect(String(issues)).toContain('id');
    });

    it('повідомляє Sentry про розбіжність контракту', async () => {
        const Sentry = await import('@sentry/react');
        validate(Worker, { id: 'нi' }, 'worker');
        expect(Sentry.captureMessage).toHaveBeenCalled();
    });
});

describe('validateList', () => {
    it('повертає елементи, коли масив коректний', () => {
        const rows = [{ id: 1, full_name: 'А' }, { id: 2, full_name: 'Б' }];
        expect(validateList(Worker, rows, 'workers')).toEqual(rows);
    });

    it('повертає порожній масив, якщо замість списку прийшов об’єкт', () => {
        // Here an empty array is the correct answer: the caller is about to call
        // .map(), and an empty list beats a crashed render.
        expect(validateList(Worker, { data: [] }, 'workers')).toEqual([]);
    });

    it('не втрачає рядки, у яких зіпсовано лише частину полів', () => {
        const rows = [{ id: 1, full_name: 'А' }, { id: 'два', full_name: 'Б' }];
        expect(validateList(Worker, rows, 'workers')).toHaveLength(2);
    });

    it('не падає на null', () => {
        expect(validateList(Worker, null, 'workers')).toEqual([]);
    });
});
