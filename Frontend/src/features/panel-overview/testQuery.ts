import { vi } from 'vitest';

/**
 * The slice of a query result the cards of «Огляд» read, for the card tests:
 * an answer, a read in flight, a read that failed with or without an earlier
 * answer in the cache.
 */
export const answered = <T>(data: T) => ({
    data,
    isPending: false as const,
    isError: false as const,
    dataUpdatedAt: Date.parse('2026-11-06T10:40:00Z'),
    refetch: vi.fn(),
});

export const pending = () => ({
    data: undefined,
    isPending: true as const,
    isError: false as const,
    dataUpdatedAt: 0,
    refetch: vi.fn(),
});

export const failed = <T>(data?: T) => ({
    data,
    isPending: false as const,
    isError: true as const,
    // 12:31 in Kyiv: the hour the stale answer is named by.
    dataUpdatedAt: data === undefined ? 0 : Date.parse('2026-11-06T10:31:00Z'),
    refetch: vi.fn(),
});
