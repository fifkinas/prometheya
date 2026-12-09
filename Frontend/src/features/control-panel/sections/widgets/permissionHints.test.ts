import { describe, expect, it } from 'vitest';

import { bundleBlock, EXTERNAL_ONLY_REASON } from './permissionHints';

describe('bundleBlock and the external-only right («ЗВ-4»)', () => {
    const viewFloor = { external_only: true };

    it('greys «Бачить цех наживо» on a plant bundle with the server’s sentence', () => {
        expect(bundleBlock(viewFloor, { rank: 6, checked: false, isProgrammer: true })).toBe(
            EXTERNAL_ONLY_REASON,
        );
    });

    it('opens it on an outside partner’s bundle', () => {
        expect(
            bundleBlock(viewFloor, {
                rank: 2,
                checked: false,
                isProgrammer: false,
                isExternal: true,
            }),
        ).toBeUndefined();
    });

    it('never blocks taking it off', () => {
        expect(
            bundleBlock(viewFloor, { rank: 2, checked: true, isProgrammer: false }),
        ).toBeUndefined();
    });
});
