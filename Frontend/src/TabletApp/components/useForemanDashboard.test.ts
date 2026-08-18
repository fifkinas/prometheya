/**
 * The post filter on the foreman's «Явка».
 *
 * It used to ADMIT rather than block: a worker rendered only if his post was
 * explicitly `true` in a map that starts empty and is persisted to
 * localStorage. So a fresh tablet showed nobody, and a tablet where someone had
 * once tapped «Паяльники» showed only those forever — every post added later
 * through «Довідник посад» stayed invisible while the header kept counting the
 * whole factory. These tests pin the rule that replaced it.
 */
import { beforeEach, describe, expect, it } from 'vitest';

import { useForemanStore } from '@/store/useForemanStore';
import { isPostVisible } from './useForemanDashboard';

describe('isPostVisible', () => {
    it('shows a post nobody has touched', () => {
        // The regression: «Фрезерувальник» is added to the dictionary today and
        // must appear on a tablet whose filters were last touched last year.
        expect(isPostVisible({}, 'Фрезерувальник')).toBe(true);
        expect(isPostVisible({ solderer: false }, 'welder')).toBe(true);
    });

    it('hides only a post explicitly switched off', () => {
        expect(isPostVisible({ solderer: false }, 'solderer')).toBe(false);
        expect(isPostVisible({ solderer: true }, 'solderer')).toBe(true);
    });

    it('matches a legacy spelling to the post it really is', () => {
        // The DB holds «Паяльщик» on older rows and `solderer` on newer ones.
        // Unnormalized they are two different filter keys for one trade.
        expect(isPostVisible({ solderer: false }, 'Паяльщик')).toBe(false);
        expect(isPostVisible({ solderer: false }, 'Паяльник')).toBe(false);
    });

    it('treats a worker with no post as visible', () => {
        expect(isPostVisible({}, null)).toBe(true);
        expect(isPostVisible({}, '')).toBe(true);
    });
});

describe('toggleFilter', () => {
    beforeEach(() => {
        useForemanStore.setState({ activeFilters: {} });
    });

    it('hides on the first tap, because an untouched post is already shown', () => {
        useForemanStore.getState().toggleFilter('solderer');
        expect(useForemanStore.getState().activeFilters.solderer).toBe(false);
    });

    it('brings a hidden post back on the second tap', () => {
        const { toggleFilter } = useForemanStore.getState();
        toggleFilter('solderer');
        toggleFilter('solderer');
        expect(useForemanStore.getState().activeFilters.solderer).toBe(true);
        expect(isPostVisible(useForemanStore.getState().activeFilters, 'solderer')).toBe(true);
    });
});
