// @vitest-environment node
import { readdirSync, readFileSync } from 'node:fs';
import { join, relative, resolve, sep } from 'node:path';
import ts from 'typescript';
import { describe, expect, it } from 'vitest';

/**
 * No long dash in any text a person reads (the owner's rule, 10.12.2026).
 *
 * U+2014 and U+2013 are out of every string a worker, a foreman or the
 * director can see; the plain hyphen takes their place («9-19», « - »). A
 * line-based grep cannot tell a string from a comment or a regular
 * expression, so the check parses every non-test `.ts`/`.tsx` file under
 * `src` with the TypeScript compiler and reads only the tokens that become
 * text: string literals, template literals (whole, head, middle and tail) and
 * JSX text. The parser drives the scanner, which is what tokenises a template
 * continuation or a run of JSX text correctly. JSON files under `src` are read
 * by their string values. Comments, identifiers and regular expressions are a
 * later pass and are not read here.
 */

const NEWLINE = String.fromCharCode(10);
const SRC = resolve(process.cwd(), 'src');

const DASH = /[–—]/;

/** The same characters written as HTML entities, which JSX text and attributes would render. */
const DASH_ENTITY = /&(?:mdash|ndash|#821[12]|#x201[34]);/i;

/** Cheap filter: a file with none of these cannot have a hit, so it is not parsed. */
const MAYBE = /[–—]|\\u\{?201[34]|&(?:mdash|ndash|#821[12]|#x201[34]);/i;

/**
 * The files two other builders were editing when this check landed (18.12.2026):
 * exactly the frontend lines of `session-tools/dash/busy_files.txt`, some not
 * created yet and some tests (tests are never read here anyway). The second pass
 * sweeps them after those merges and empties this list.
 */
const NOT_YET = new Set([
    'api/assistant.api.ts',
    'api/director.api.ts',
    'api/orders.api.ts',
    'api/payments.schema.ts',
    'api/shipments.api.ts',
    'api/staff.api.ts',
    'features/assistant/AssistantScreen.test.tsx',
    'features/assistant/AssistantScreen.tsx',
    'features/assistant/PresetPicker.tsx',
    'features/assistant/SearchAnswer.tsx',
    'features/assistant/assistantRoutes.test.ts',
    'features/assistant/presets.ts',
    'features/assistant/useAssistantPick.ts',
    'features/assistant/useHandedQuestion.test.tsx',
    'features/assistant/useHandedQuestion.ts',
    'features/assistant/usePresetChoice.ts',
    'features/control-panel/GlobalSearch.test.tsx',
    'features/control-panel/GlobalSearch.tsx',
    'features/control-panel/sections/ShipmentsTab.test.tsx',
    'features/control-panel/sections/orders/OrderPage.test.tsx',
    'features/control-panel/sections/orders/OrderPage.tsx',
    'features/control-panel/sections/orders/form/OrderFiles.tsx',
    'features/control-panel/sections/orders/shipments/TruckRow.tsx',
    'features/control-panel/sections/orders/shipments/waybillFiles.ts',
    'features/control-panel/sections/payments/ExportedDayConfirm.tsx',
    'features/control-panel/sections/payments/PayDayModal.test.tsx',
    'features/control-panel/sections/payments/PayDayModal.tsx',
    'features/control-panel/sections/payments/WorkerPaymentsPanel.test.tsx',
    'features/control-panel/sections/payments/WorkerPaymentsPanel.tsx',
    'features/control-panel/sections/payments/payments.utils.ts',
    'features/control-panel/sections/system/AssistantSettingsCard.test.tsx',
    'features/control-panel/sections/system/AssistantSettingsCard.tsx',
    'features/panel/PanelApp.ask.test.tsx',
    'features/panel/PanelApp.tsx',
    'features/people/PersonPageBody.test.tsx',
    'features/people/PersonPageBody.tsx',
    'features/staff/IncompleteWorkersPanel.test.tsx',
    'features/staff/RegisterWorkerPanel.test.tsx',
    'features/staff/RegisterWorkerPanel.tsx',
    'lib/employment.test.ts',
    'lib/employment.ts',
]);

const TEXT_KINDS = new Set<ts.SyntaxKind>([
    ts.SyntaxKind.StringLiteral,
    ts.SyntaxKind.NoSubstitutionTemplateLiteral,
    ts.SyntaxKind.TemplateHead,
    ts.SyntaxKind.TemplateMiddle,
    ts.SyntaxKind.TemplateTail,
    ts.SyntaxKind.JsxText,
]);

/** Every 1-based line in `source` where a text token carries a long dash. */
function dashLinesInCode(name: string, source: string): number[] {
    const file = ts.createSourceFile(
        name,
        source,
        ts.ScriptTarget.Latest,
        true,
        name.endsWith('.tsx') ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
    );
    const lines: number[] = [];
    const visit = (node: ts.Node) => {
        if (TEXT_KINDS.has(node.kind)) {
            // JSX text owns its whitespace; any other token starts after its trivia.
            const start = node.kind === ts.SyntaxKind.JsxText ? node.pos : node.getStart(file);
            // `text` is the cooked value, so an escaped "—" is caught too;
            // the raw slice is where an entity in JSX would be written.
            const raw = source.slice(start, node.end);
            const cooked = (node as ts.LiteralLikeNode).text;
            if (DASH.test(cooked) || DASH_ENTITY.test(raw)) {
                const at = raw.search(DASH);
                const offset = start + Math.max(at, 0);
                lines.push(file.getLineAndCharacterOfPosition(offset).line + 1);
            }
        }
        ts.forEachChild(node, visit);
    };
    visit(file);
    return lines;
}

/** Every 1-based line in a JSON document where a string value carries a long dash. */
function dashLinesInJson(source: string): number[] {
    const lines: number[] = [];
    const token = /"(?:[^"\\]|\\.)*"(\s*:)?/g;
    for (let match = token.exec(source); match; match = token.exec(source)) {
        if (match[1] !== undefined) continue; // a key, not a value
        const value: unknown = JSON.parse(match[0]);
        if (typeof value === 'string' && DASH.test(value)) {
            lines.push(source.slice(0, match.index).split(NEWLINE).length);
        }
    }
    return lines;
}

function sourceFiles(dir: string, acc: string[] = []): string[] {
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
        const full = join(dir, entry.name);
        if (entry.isDirectory()) sourceFiles(full, acc);
        else if (/[.](tsx?|json)$/.test(entry.name) && !/[.]test[.]tsx?$/.test(entry.name)) {
            acc.push(full);
        }
    }
    return acc;
}

describe('no long dash in the text a person reads', () => {
    it('no string, template or JSX text under src carries U+2014 or U+2013', () => {
        const offences: string[] = [];
        for (const file of sourceFiles(SRC)) {
            const path = relative(SRC, file).split(sep).join('/');
            if (NOT_YET.has(path)) continue;
            const source = readFileSync(file, 'utf8');
            if (!MAYBE.test(source)) continue;
            const lines = path.endsWith('.json')
                ? dashLinesInJson(source)
                : dashLinesInCode(path, source);
            for (const line of lines) offences.push(`src/${path}:${line}`);
        }
        expect(offences).toEqual([]);
    }, 60_000);

    it('the check reads every kind of text token and nothing else', () => {
        const em = String.fromCharCode(0x2014);
        const en = String.fromCharCode(0x2013);
        const sample = [
            `const a = 'Склад ${em} залишки';`,
            'const b = `9' + en + '19`;',
            'const c = `з ${a} ' + em + ' ${b} ' + em + ' кінець`;',
            `const d = <p title="Розмір ${em} з картки">Далі ${em} поточний виріб</p>;`,
            'const e = <p>Етап &mdash; чверть</p>;',
            "const f = 'escaped \\u2014 dash';",
            `// a comment ${em} is a later pass`,
            `const g = /a ${em} b/;`,
            'const h = "plain - hyphen";',
        ].join(NEWLINE);
        // a: line 1; b: 2; c: middle and tail on 3; d: attribute and text on 4; e: 5; f: 6.
        expect(dashLinesInCode('sample.tsx', sample)).toEqual([1, 2, 3, 3, 4, 4, 5, 6]);

        const json = [
            '{',
            `  "title": "Склад ${em} залишки",`,
            `  "key ${em} only": "ні",`,
            '  "n": 1',
            '}',
        ].join(NEWLINE);
        expect(dashLinesInJson(json)).toEqual([2]);
    });
});
