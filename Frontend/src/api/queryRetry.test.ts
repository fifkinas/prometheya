/**
 * The default retry, through a real QueryClient: counted calls, because «a 403 was
 * asked four times» was the finding and the predicate alone would not show it.
 */

import { QueryClient } from '@tanstack/react-query';
import { describe, expect, it, vi } from 'vitest';

import { ApiError } from './client';
import { retryUnlessRefused } from './queryRetry';

async function callsUntilItGivesUp(error: unknown): Promise<number> {
    const client = new QueryClient({
        defaultOptions: { queries: { retry: retryUnlessRefused, retryDelay: 0 } },
    });
    const queryFn = vi.fn().mockRejectedValue(error);
    await expect(client.fetchQuery({ queryKey: ['retry'], queryFn })).rejects.toBe(error);
    return queryFn.mock.calls.length;
}

describe('retryUnlessRefused', () => {
    it.each([400, 401, 403, 404, 409, 422, 429])('a %i is said at once', async (status) => {
        expect(await callsUntilItGivesUp(new ApiError(status, { detail: 'Ні' }))).toBe(1);
    });

    it('a 500 keeps its three retries: the backend may be booting', async () => {
        expect(await callsUntilItGivesUp(new ApiError(500, { detail: 'Збій' }))).toBe(4);
    });

    it('a dead network keeps its three retries', async () => {
        expect(await callsUntilItGivesUp(new TypeError('Failed to fetch'))).toBe(4);
    });
});
