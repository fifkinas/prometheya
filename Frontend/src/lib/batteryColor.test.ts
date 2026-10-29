// @vitest-environment node
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

import {
    DARK_FILL,
    FLOOR,
    MAX_STEPS,
    STEP,
    effectiveColor,
    shade,
    textOn,
    type BatteryColor,
} from './batteryColor';

/**
 * The browser's half of one colour rule, run against the file the backend runs.
 *
 * `battery_colors.fixture.json` is a byte-identical copy of
 * `Backend/tests/fixtures/battery_colors.json`, and a pytest fails if the two
 * ever differ. Read off disk rather than imported, the way the article
 * fixture is: `readFileSync` runs the same bytes pytest compares.
 */
const FIXTURE = join(process.cwd(), 'src/lib/battery_colors.fixture.json');

interface ColorCase {
    reason: string;
    group_color: string | null;
    override: string | null;
    revision: number | null;
    expected: BatteryColor | null;
}

interface Fixture {
    constants: { step: number; floor: number; max_steps: number; dark_fill: number };
    cases: ColorCase[];
}

const fixture = JSON.parse(readFileSync(FIXTURE, 'utf-8')) as Fixture;

describe('the battery colour rule (the shared fixture)', () => {
    it.each(fixture.cases.map((c) => [c.reason, c] as const))('%s', (_reason, c) => {
        expect(effectiveColor(c.group_color, c.override, c.revision)).toEqual(c.expected);
    });

    it('the fixture constants are the module constants', () => {
        expect(fixture.constants).toEqual({
            step: STEP,
            floor: FLOOR,
            max_steps: MAX_STEPS,
            dark_fill: DARK_FILL,
        });
    });
});

describe('shade', () => {
    it('stops after three steps', () => {
        expect(shade('#6cb4ee', 9)).toBe(shade('#6cb4ee', 4));
        expect(shade('#6cb4ee', 3)).not.toBe(shade('#6cb4ee', 4));
    });

    it('leaves revision 01 and a missing revision alone', () => {
        expect(shade('#226e36', 1)).toBe('#226e36');
        expect(shade('#226e36', null)).toBe('#226e36');
    });

    it('puts white on black and the ink on white', () => {
        expect(textOn('#000000')).toBe('#ffffff');
        expect(textOn('#ffffff')).toBe('#111111');
    });
});
