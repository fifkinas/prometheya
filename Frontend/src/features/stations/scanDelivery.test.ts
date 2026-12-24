// @vitest-environment node
import { readdirSync, readFileSync } from 'node:fs';
import { join, relative, resolve, sep } from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * A scan reaches the device's outbox only through `deliver`, and `deliver`
 * runs only when its mutation runs («АУ-1», the audit of 24.12.2026, A9-1).
 *
 * TanStack's default network mode pauses a mutation while the browser says
 * «offline» and never calls its function, so a scan made while the table's
 * own link was down lived in the page's memory alone and died with the page.
 * So every mutation that calls `deliver` names `networkMode: 'always'`, and
 * `deliver` is called from nowhere else.
 */

const SRC = resolve(process.cwd(), 'src');

/** The file takes `deliver` from the outbox, not one of its own by that name. */
const TAKES_DELIVER = /import\s*\{[^}]*\bdeliver\b[^}]*\}\s*from\s*'[^']*scanOutbox'/;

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

/** The text of the `useMutation(...)` call that holds the character at `at`, or null. */
function mutationAround(text: string, at: number): string | null {
    const start = text.lastIndexOf('useMutation(', at);
    if (start === -1) return null;
    let depth = 0;
    for (let i = start + 'useMutation'.length; i < text.length; i += 1) {
        if (text[i] === '(') depth += 1;
        else if (text[i] === ')') {
            depth -= 1;
            if (depth === 0) return i > at ? text.slice(start, i + 1) : null;
        }
    }
    return null;
}

/** Every `deliver(` of the file whose mutation would pause while offline. */
function pausedDeliveries(text: string): number[] {
    const offences: number[] = [];
    for (const match of text.matchAll(/\bdeliver\(/g)) {
        const mutation = mutationAround(text, match.index);
        if (mutation === null || !/^\s*networkMode: 'always',$/m.test(mutation)) {
            offences.push(text.slice(0, match.index).split('\n').length);
        }
    }
    return offences;
}

describe('a scan is stored on the device whatever the browser says about the network', () => {
    const files = sourceFiles(SRC)
        .map((file) => ({
            path: relative(SRC, file).split(sep).join('/'),
            text: readFileSync(file, 'utf8'),
        }))
        .filter(({ text }) => TAKES_DELIVER.test(text));

    it('finds the four stations', () => {
        expect(files.map(({ path }) => path).sort()).toEqual([
            'features/stations/AssemblyStation.tsx',
            'features/stations/PackingStation.tsx',
            'features/stations/TestingStation.tsx',
            'features/stations/WeldSolderStation.tsx',
        ]);
    });

    it("every call of deliver() stands in a mutation with networkMode: 'always'", () => {
        const offences = files.flatMap(({ path, text }) =>
            pausedDeliveries(text).map((line) => `${path}:${line}`),
        );
        expect(offences).toEqual([]);
    });

    it('the check itself sees a mutation without the mode, and a call outside one', () => {
        const paused = 'useMutation({\n    mutationFn: () => deliver(work),\n});';
        const always =
            "useMutation({\n    networkMode: 'always',\n    mutationFn: () => deliver(work),\n});";
        expect(pausedDeliveries(paused)).toEqual([2]);
        expect(pausedDeliveries(always)).toEqual([]);
        expect(pausedDeliveries(`${always}\nvoid deliver(work);`)).toEqual([5]);
    });
});
