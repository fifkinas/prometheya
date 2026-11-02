import { describe, expect, it } from 'vitest';

import { kioskLine } from './words';

const unit = (code: string, label_uk: string | null = null) => ({ code, label_uk });

describe('kioskLine', () => {
    it('draws no table for the code-less kiosk unit of a sticker-homed PC', () => {
        // The owner's panel on 02.11.2026 said «стіл «»».
        expect(kioskLine({ kiosk_units: [unit('')], screens_open: 0 })).toBe('не показує стіл');
    });

    it('names the table the page stands at when the kiosk unit names none', () => {
        const page = { code: 'a1_0', label_uk: 'Збирання 1' };
        expect(kioskLine({ kiosk_units: [unit('')], screens_open: 0, page })).toBe(
            'стіл «Збирання 1»',
        );
    });

    it('says the page names no table while it waits on the bare station screen', () => {
        const page = { code: null, label_uk: null };
        expect(kioskLine({ kiosk_units: [unit('')], screens_open: 0, page })).toBe(
            'не показує стіл',
        );
    });

    it('keeps naming the tables a kiosk shows, without the empty one', () => {
        expect(
            kioskLine({ kiosk_units: [unit('1_1', 'Збирання 1'), unit('')], screens_open: 1 }),
        ).toBe('стіл «Збирання 1» · екран відкритий');
        expect(
            kioskLine({
                kiosk_units: [unit('1_1', 'Збирання 1'), unit('2_1')],
                screens_open: 0,
            }),
        ).toBe('столи «Збирання 1», «2_1»');
    });

    it('says the same with no kiosk unit at all', () => {
        expect(kioskLine({ kiosk_units: [], screens_open: 0 })).toBe('не показує стіл');
    });
});
