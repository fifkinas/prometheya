import { routeTarget } from './assistantRoutes';

/**
 * An answer cut into blocks («ПМ-1a» D10): paragraphs, numbered steps, and
 * «Відкрити: <route>» lines whose route the map knows. A button line naming
 * anything else stays a line of the paragraph it stands in (D3).
 */

export type Block =
    | { kind: 'paragraph'; lines: string[] }
    | { kind: 'steps'; items: string[] }
    | { kind: 'open'; route: string; path: string; label: string };

const STEP = /^\s*\d+[.)]\s+(.*)$/;
const OPEN = /^\s*Відкрити:\s*([a-z]+\/[a-z]+)\s*$/;

/** The answer cut into blocks; exported for the tests. */
export function parseAnswer(text: string): Block[] {
    const blocks: Block[] = [];
    let paragraph: string[] = [];
    let steps: string[] = [];
    const flush = () => {
        if (paragraph.length) blocks.push({ kind: 'paragraph', lines: paragraph });
        if (steps.length) blocks.push({ kind: 'steps', items: steps });
        paragraph = [];
        steps = [];
    };
    for (const raw of text.split(/\r?\n/)) {
        const line = raw.trimEnd();
        if (!line.trim()) {
            flush();
            continue;
        }
        const open = OPEN.exec(line);
        const target = open?.[1] ? routeTarget(open[1]) : null;
        if (open?.[1] && target) {
            flush();
            blocks.push({ kind: 'open', route: open[1], ...target });
            continue;
        }
        const step = STEP.exec(line);
        if (step) {
            if (paragraph.length) {
                blocks.push({ kind: 'paragraph', lines: paragraph });
                paragraph = [];
            }
            steps.push(step[1] ?? '');
            continue;
        }
        if (steps.length) {
            blocks.push({ kind: 'steps', items: steps });
            steps = [];
        }
        paragraph.push(line.trim());
    }
    flush();
    return blocks;
}
