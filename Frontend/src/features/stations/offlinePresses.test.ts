// @vitest-environment node
import { readdirSync, readFileSync } from 'node:fs';
import { join, relative, resolve, sep } from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * What must not wait for the network inside the page («АУ-1», the audit of
 * 24.12.2026): a scan, and a press that would be wrong an hour later.
 *
 * A scan reaches the device's outbox only through `deliver`, and `deliver`
 * runs only when its mutation runs (A9-1).
 *
 * TanStack's default network mode pauses a mutation while the browser says
 * «offline» and never calls its function, so a scan made while the table's
 * own link was down lived in the page's memory alone and died with the page.
 * So every mutation that calls `deliver` names `networkMode: 'always'`, and
 * `deliver` is called from nowhere else.
 *
 * The same pause sent a badge, a stock movement or a print by itself when the
 * link came back (A9-13). Those mutations name the mode too, so the press fails
 * at once and is made again by a person.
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

const RUNS_OFFLINE = /^\s*networkMode: 'always',$/m;

/** Every `deliver(` of the file whose mutation would pause while offline. */
function pausedDeliveries(text: string): number[] {
    const offences: number[] = [];
    for (const match of text.matchAll(/\bdeliver\(/g)) {
        const mutation = mutationAround(text, match.index);
        if (mutation === null || !RUNS_OFFLINE.test(mutation)) {
            offences.push(text.slice(0, match.index).split('\n').length);
        }
    }
    return offences;
}

const SOURCES = sourceFiles(SRC).map((file) => ({
    path: relative(SRC, file).split(sep).join('/'),
    text: readFileSync(file, 'utf8'),
}));

describe('a scan is stored on the device whatever the browser says about the network', () => {
    const files = SOURCES.filter(({ text }) => TAKES_DELIVER.test(text));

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

/**
 * The calls behind the badge seat, the stock movements, the recall of a shift
 * and every button that puts a sticker out of a printer. Three hooks are handed their call by the
 * screen, so they are named by the hook's own word for it.
 */
const PRESSES = [
    'authApi.stationBadge(',
    'directorApi.addTransaction(',
    'directorApi.addTransfer(',
    // The foreman's own take and return, and the recall of a handed-in shift.
    'foremanApi.recordWarehouseMove(',
    'foremanApi.reopenShift(',
    // The stations and the worker's phone.
    'productionApi.createUnits(',
    'productionApi.createMyTableUnits(',
    'productionApi.finishRun(',
    'productionApi.finishMyTableRun(',
    'productionApi.reprint(',
    'productionApi.reprintMyTableUnit(',
    'transport.resume(',
    'send(vars.runId',
    'reprintCall(',
    'staffApi.printBadge(',
    // The panel.
    'productionApi.continuePanelLabelRun(',
    'productionApi.reprintChanged(',
    'staffApi.printWorkerLabels(',
    'staffApi.printTraineeLabels(',
    'staffApi.printBatteryLabels(',
    'staffApi.printBatterySpecLabels(',
    'staffApi.printBoxLabels(',
    'staffApi.testPrint(',
    'staffApi.testPrintKind(',
    'labelLayoutsApi.testPrint(',
    'devicesApi.printPcSticker(',
    'adminApi.issueWorkerBadge(',
];

describe('a badge, a stock movement and a print never fire by themselves on reconnect', () => {
    /** Where the call stands in a mutation. Outside one it is not paused at all. */
    const mutationsOf = (call: string) =>
        SOURCES.flatMap(({ path, text }) => {
            const found: { path: string; runs: boolean }[] = [];
            for (let at = text.indexOf(call); at !== -1; at = text.indexOf(call, at + 1)) {
                const mutation = mutationAround(text, at);
                if (mutation) found.push({ path, runs: RUNS_OFFLINE.test(mutation) });
            }
            return found;
        });

    it.each(PRESSES)("%s) stands in a mutation with networkMode: 'always'", (call) => {
        const mutations = mutationsOf(call);
        // A renamed call would leave its line here checking nothing.
        expect(mutations).not.toEqual([]);
        expect(mutations.filter(({ runs }) => !runs).map(({ path }) => path)).toEqual([]);
    });
});
