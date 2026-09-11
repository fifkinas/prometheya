import { afterEach, describe, expect, it } from 'vitest';

import { useForemanStore } from './useForemanStore';

/**
 * The two «Статус» switches are session-local since 11.09.2026. They replaced
 * a single-select tab strip, so every tablet that ever tapped it has one of
 * the two stored as `false` — and zustand merges what is stored over the
 * defaults on load. These pin both halves: nothing new is written, and what
 * was written before is dropped on the way in.
 */
describe('useForemanStore and the presence switches', () => {
    afterEach(() => {
        window.localStorage.clear();
        useForemanStore.setState({ showPresent: true, showAbsent: true, activeFilters: {} });
    });

    it('does not write the switches to storage', () => {
        const { partialize } = useForemanStore.persist.getOptions();
        const written = partialize?.(useForemanStore.getState());

        expect(written).not.toHaveProperty('showPresent');
        expect(written).not.toHaveProperty('showAbsent');
        expect(written).toHaveProperty('activeFilters');
    });

    it('brings both lists back on a tablet that stored «Відсутні» off under the old strip', async () => {
        useForemanStore.setState({ showPresent: true, showAbsent: true });
        window.localStorage.setItem(
            'foreman-ui-storage',
            JSON.stringify({
                state: {
                    foremanStep: 'ATTENDANCE',
                    searchQuery: '',
                    showPresent: true,
                    showAbsent: false,
                    activeFilters: { welder: false },
                },
                version: 1,
            }),
        );

        await useForemanStore.persist.rehydrate();

        expect(useForemanStore.getState().showAbsent).toBe(true);
        expect(useForemanStore.getState().showPresent).toBe(true);
        // Everything else a v1 tablet stored survives the migration.
        expect(useForemanStore.getState().activeFilters).toEqual({ welder: false });
    });

    it('still resets the post filter on a store older than v1', async () => {
        window.localStorage.setItem(
            'foreman-ui-storage',
            JSON.stringify({
                state: {
                    foremanStep: 'ATTENDANCE',
                    searchQuery: '',
                    activeFilters: { welder: true },
                },
                version: 0,
            }),
        );

        await useForemanStore.persist.rehydrate();

        expect(useForemanStore.getState().activeFilters).toEqual({});
    });
});
