import { describe, expect, it } from 'vitest';

import { entryDirection } from './panelMotion';

describe('The direction a screen of «Панель» enters from', () => {
    it('comes from the right for a tab to the right in the same section', () => {
        expect(entryDirection('/panel/people/list', '/panel/people/payments')).toBe('right');
    });

    it('comes from the left for a tab to the left in the same section', () => {
        expect(entryDirection('/panel/people/payments', '/panel/people/list')).toBe('left');
    });

    it('comes from below for a section lower in the rail, whatever the tabs', () => {
        // «Огляд» is the first section, «Склад» far below it.
        expect(entryDirection('/panel/overview/hall', '/panel/warehouse/stock')).toBe('down');
    });

    it('comes from above for a section higher in the rail', () => {
        expect(entryDirection('/panel/security/journal', '/panel/shift/hours')).toBe('up');
    });

    it('follows the registry, not the order of the addresses’ words', () => {
        // «Зміна» stands above «Люди» in the registry although «people» < «shift».
        expect(entryDirection('/panel/people/list', '/panel/shift/hours')).toBe('up');
        // «Сьогодні» is left of «Зал» although «hall» < «today».
        expect(entryDirection('/panel/overview/today', '/panel/overview/hall')).toBe('right');
    });

    it('plays nothing on the first paint, the same tab, a person or the door', () => {
        expect(entryDirection(null, '/panel/people/list')).toBeNull();
        expect(entryDirection('/panel/people/list', '/panel/people/list')).toBeNull();
        expect(entryDirection('/panel/people/list', null)).toBeNull();
        expect(entryDirection('/panel/people/31', '/panel/people/list')).toBeNull();
    });
});
