import { routeTarget } from './assistantRoutes';

/**
 * An answer cut into blocks («ПМ-1a» D10): paragraphs, numbered steps, and
 * «Відкрити: <route>» lines whose route the map knows. A button line naming
 * anything else stays a line of the paragraph it stands in (D3).
 *
 * «ПМ-2b» (P-195.3): a clarifying question, a line «Питання: …» with the line
 * «Варіанти: a | b | c» under it (the options may be missing), is an `ask`
 * block; the question form draws its options as chips. A «Варіанти:» line
 * that follows no question stays text.
 */

export interface AskBlock {
    kind: 'ask';
    question: string;
    options: string[];
}

export type Block =
    | { kind: 'paragraph'; lines: string[] }
    | { kind: 'steps'; items: string[] }
    | { kind: 'open'; route: string; path: string; label: string }
    | AskBlock;

const STEP = /^\s*\d+[.)]\s+(.*)$/;
const OPEN = /^\s*Відкрити:\s*([a-z]+\/[a-z]+)\s*$/;
// The model may number or bullet the lines; the words after the label count.
const ASK = /^\s*(?:(?:\d+[.)]|[-*•])\s+)?(?:\*\*)?Питання:(?:\*\*)?\s*(.+)$/;
const OPTIONS = /^\s*(?:[-*•]\s+)?(?:\*\*)?Варіанти:(?:\*\*)?\s*(.*)$/;

/** The clarifying questions of an answer, in order. */
export function asksOf(blocks: Block[]): AskBlock[] {
    return blocks.filter((block): block is AskBlock => block.kind === 'ask');
}

/**
 * The message the clarifying round sends (P-195.3, «ПМ-2d»): a question
 * answered with its answer after it, one left alone as «не важливо».
 */
export function answersMessage(asks: AskBlock[], answers: (string | undefined)[]): string {
    const lines = asks.map((ask, index) => {
        const given = answers[index]?.trim();
        return `${index + 1}. ${ask.question} ${given || 'не важливо'}`;
    });
    return ['Відповіді на уточнення:', ...lines].join('\n');
}

export const NO_CLARIFYING = 'Відповідайте без уточнень.';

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
        const ask = ASK.exec(line);
        if (ask?.[1]?.trim()) {
            flush();
            blocks.push({
                kind: 'ask',
                question: ask[1].replace(/\*\*\s*$/, '').trim(),
                options: [],
            });
            continue;
        }
        const options = OPTIONS.exec(line);
        const last = blocks[blocks.length - 1];
        if (options && last?.kind === 'ask' && !paragraph.length && !steps.length) {
            if (!last.options.length) {
                last.options = (options[1] ?? '')
                    .split('|')
                    .map((option) => option.trim())
                    .filter(Boolean);
            }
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
