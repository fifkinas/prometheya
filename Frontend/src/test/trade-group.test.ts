// @vitest-environment node
import { readdirSync, readFileSync } from 'node:fs';
import { join, relative, resolve, sep } from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * One way to ask which trade a post belongs to, and only one.
 *
 * B-6 was a substring test: `'senior_solderer'.includes('solderer')` is true
 * by accident, `'Стажер паяльщик'.includes('solderer')` is false by accident,
 * and a post a director invents contains no English trade word at all. It was
 * fixed in `WorkerPicker` and came straight back in `WorkLogsTab`, where the
 * output form guessed the process the same way for another two months (C-6).
 *
 * So the rule is mechanical now: nothing outside `lib/roles.ts` may decide a
 * trade by looking for a trade word inside a string. `tradeGroupOf` is the
 * question; `TRADE_GROUPS` holds the membership, trainees and legacy
 * spellings included.
 */

const NEWLINE = String.fromCharCode(10);
const SRC = resolve(process.cwd(), 'src');

/**
 * A trade word being searched for INSIDE a string:
 * `x.includes('solderer')`, `.startsWith("зварник")`, `.indexOf('welder')`.
 *
 * The six alternatives are every spelling this mistake has been made with —
 * three English keys, two Ukrainian post names and the legacy «пайщик».
 */
const SUBSTRING_TEST =
    /\.(?:includes|startsWith|endsWith|indexOf|search)\(\s*['"`][^'"`]*(?:solderer|welder|assembler|паяльщик|зварник|пайщик)/i;

/**
 * Comments are where this rule is explained, not where it is broken.
 *
 * No `$` on either: the repo checks out CRLF, `.` does not match a carriage
 * return, so an anchored pattern matches nothing on any line of any file here
 * — which quietly turned this whole check into a no-op that still flagged the
 * two comments describing the bug. `.*` already runs to the end of the line.
 */
const LINE_COMMENT = /\/\/.*/;
const DOC_LINE = /^\s*\*.*/;

/**
 * Where the membership lists legitimately live. `roles.ts` spells the keys
 * out — that is the fix, not the bug — and its own test reads them back.
 */
const ALLOWED = new Set(['lib/roles.ts', 'lib/roles.test.ts', 'test/trade-group.test.ts']);

function sourceFiles(dir: string, acc: string[] = []): string[] {
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
        const full = join(dir, entry.name);
        if (entry.isDirectory()) sourceFiles(full, acc);
        else if (/[.]tsx?$/.test(entry.name)) acc.push(full);
    }
    return acc;
}

describe('trade membership is asked, never guessed', () => {
    it('no file outside lib/roles.ts looks for a trade word inside a string', () => {
        const offenders: string[] = [];

        for (const file of sourceFiles(SRC)) {
            const key = relative(SRC, file).split(sep).join('/');
            if (ALLOWED.has(key)) continue;

            const lines = readFileSync(file, 'utf-8').split(NEWLINE);
            lines.forEach((line, index) => {
                const code = line.replace(LINE_COMMENT, '').replace(DOC_LINE, '');
                if (SUBSTRING_TEST.test(code)) offenders.push(`${key}:${index + 1}`);
            });
        }

        expect(
            offenders,
            'Ask tradeGroupOf() from lib/roles.ts instead of matching a trade word as a substring (audit B-6, C-6).',
        ).toEqual([]);
    });
});
