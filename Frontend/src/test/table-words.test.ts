// @vitest-environment node
import { readdirSync, readFileSync } from 'node:fs';
import { join, relative, resolve, sep } from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * The floor says «стіл», nothing else («Я-21», plan P-161 D6).
 *
 * The same table used to be called a table, a workplace («робоче місце») and
 * a station («станція») on three screens, and a person reading a refusal
 * about the station could not tell whether that was the tablet, the PC or the
 * table. So no string a person can see may say either word any more; only the
 * radio keeps its «станція» — a radio station is a different thing.
 *
 * Comments and test names may still use the words to explain this rule: the
 * check reads string and template literals and JSX text, not comments.
 */

const NEWLINE = String.fromCharCode(10);
const SRC = resolve(process.cwd(), 'src');

/** The two words in any of their forms, as a person would read them. */
const FORBIDDEN = /робоч[а-яіїєґ']*\s+місц|станці[яїюйє]|станцій/i;

/** The radio's station is a radio station, not a table. */
const RADIO = new Set(['features/control-panel/sections/AudioTab.tsx']);

const LINE_COMMENT = /\/\/.*/;
const DOC_LINE = /^\s*(?:\/\*\*?|\*).*/;

function sourceFiles(dir: string, acc: string[] = []): string[] {
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
        const full = join(dir, entry.name);
        if (entry.isDirectory()) sourceFiles(full, acc);
        else if (/[.]tsx?$/.test(entry.name) && !/[.]test[.]tsx?$/.test(entry.name)) {
            acc.push(full);
        }
    }
    return acc;
}

describe('a table is called a table on every screen', () => {
    it('no reachable string says «робоче місце» or «станція»', () => {
        const offences: string[] = [];
        for (const file of sourceFiles(SRC)) {
            const path = relative(SRC, file).split(sep).join('/');
            if (RADIO.has(path)) continue;
            readFileSync(file, 'utf8')
                .split(NEWLINE)
                .forEach((line, index) => {
                    if (DOC_LINE.test(line)) return;
                    const code = line.replace(LINE_COMMENT, '');
                    if (FORBIDDEN.test(code)) offences.push(`${path}:${index + 1}: ${line.trim()}`);
                });
        }
        expect(offences).toEqual([]);
    });

    it('the pattern catches the forms that shipped', () => {
        for (const said of [
            'Станція пускає за цей стіл',
            'а станції за ним ще немає',
            'Назва на станції',
            'робоче місце',
            'Робочі місця цеху',
        ]) {
            expect(FORBIDDEN.test(said), said).toBe(true);
        }
        expect(FORBIDDEN.test('Стіл пускає за себе лише тих, кого тут названо')).toBe(false);
    });
});
