import { describe, expect, it } from 'vitest';

import { LABEL_SERIAL_GROUPS, articleTitle, serialGroups } from './scanTileParts';

describe('serialGroups — the serial as the label prints it («СК-17»)', () => {
    it('keeps a label serial in the one unbroken run the label draws', () => {
        expect(LABEL_SERIAL_GROUPS).toEqual([10]);
        expect(serialGroups('0000000017')).toEqual(['0000000017']);
    });

    it('returns anything that is not a label serial as it was read', () => {
        expect(serialGroups('123')).toEqual(['123']);
        expect(serialGroups('00000000170')).toEqual(['00000000170']);
        expect(serialGroups('ABC0000017')).toEqual(['ABC0000017']);
        expect(serialGroups('')).toEqual(['']);
    });
});

describe('articleTitle — the name large, the revision small', () => {
    it('splits a catalogue article into its base and a two-digit revision', () => {
        expect(articleTitle('PRO-6S3P-21700-EVE50E-01')).toEqual({
            base: 'PRO-6S3P-21700-EVE50E',
            revision: '01',
        });
        expect(articleTitle('PRO-12S2P-21700-50S-02')).toEqual({
            base: 'PRO-12S2P-21700-50S',
            revision: '02',
        });
    });

    it('draws a hand-named card whole, with no revision it does not have', () => {
        expect(articleTitle('13S4P Ebike')).toEqual({ base: '13S4P Ebike', revision: null });
        expect(articleTitle('4S2P')).toEqual({ base: '4S2P', revision: null });
    });
});
