import { vi } from 'vitest';

/**
 * An in-memory `idb-keyval` for the tests: jsdom has no IndexedDB. Used as
 * `vi.mock('idb-keyval', async () => (await import('@/test/idbKeyvalMock')).memoryIdb())`;
 * `_store` is the map behind it, for a test that reads what was kept.
 */
export function memoryIdb() {
    const store = new Map<string, unknown>();
    return {
        get: vi.fn((key: string) => Promise.resolve(store.get(key))),
        set: vi.fn((key: string, value: unknown) => {
            store.set(key, value);
            return Promise.resolve();
        }),
        update: vi.fn((key: string, updater: (old: unknown) => unknown) => {
            try {
                store.set(key, updater(store.get(key)));
                return Promise.resolve();
            } catch (error) {
                return Promise.reject(error instanceof Error ? error : new Error(String(error)));
            }
        }),
        del: vi.fn((key: string) => {
            store.delete(key);
            return Promise.resolve();
        }),
        _store: store,
    };
}
