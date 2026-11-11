// @vitest-environment node
import { readFileSync, readdirSync } from 'node:fs';
import { join, relative, resolve, sep } from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * One mechanically checkable rule from the responsive contract (docs/frontend.md).
 *
 * Whether a screen "fits" is not a question jsdom can answer -- it does no
 * layout at all -- so component tests are blind to the entire class of bug this
 * guards. What is checkable is the habit that produced it: a hard pixel width
 * on an element that then has nowhere to go on a 360px phone. The kiosk code
 * field was `w-[180px]`, and beside two 80px steppers it pushed «+» off the
 * screen; the fix, `w-full max-w-[180px]`, is the shape this test enforces.
 */

const SRC = resolve(process.cwd(), 'src');

/**
 * A pixel width that applies unconditionally.
 *
 * `sm:w-[200px]` and `lg:w-[240px]` are deliberately allowed: a fixed width
 * behind a breakpoint only takes effect where the room for it exists. So are
 * `max-w-[…]` and `min-w-[…]`, which is what the rule asks for instead --
 * hence the guard on the character before `w-`.
 */
const HARD_WIDTH = /(^|[\s"'`{])w-\[\d+px\]/;

function sourceFiles(dir: string): string[] {
    const found: string[] = [];
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
        const path = join(dir, entry.name);
        if (entry.isDirectory()) {
            found.push(...sourceFiles(path));
        } else if (/\.tsx?$/.test(entry.name)) {
            found.push(path);
        }
    }
    return found;
}

describe('responsive contract', () => {
    it('states a pixel width as max-w-, or behind a breakpoint, never as bare w-[Npx]', () => {
        const offenders: string[] = [];

        for (const file of sourceFiles(SRC)) {
            const lines = readFileSync(file, 'utf-8').split('\n');
            lines.forEach((line, index) => {
                // A comment may name the class it is explaining --
                // features/stations/kioskStyles.ts documents the `w-[180px]` it
                // replaced.
                if (/^\s*(\/\/|\/?\*)/.test(line)) return;
                if (HARD_WIDTH.test(line)) {
                    offenders.push(`${relative(SRC, file).split(sep).join('/')}:${index + 1}`);
                }
            });
        }

        expect(offenders, `w-[Npx] without a breakpoint: ${offenders.join(', ')}`).toEqual([]);
    });
});
