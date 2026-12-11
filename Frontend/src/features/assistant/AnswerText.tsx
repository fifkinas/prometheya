import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';

import { parseAnswer, type AskBlock } from './answerBlocks';

/**
 * An answer as safe text («ПМ-1a» D10): paragraphs, numbered steps, **bold**,
 * and «Відкрити: <route>» lines as buttons. Never HTML — every piece is a
 * React text node, so a `<script>` in an answer is drawn as the characters it
 * is. A button line whose route the map does not know is drawn as the plain
 * line it came as (D3: the frontend refuses any other target).
 *
 * A clarifying question («ПМ-2b») is drawn as the question and its options as
 * text; the last answer of a conversation hands in `form`, which draws each
 * one as chips and puts its buttons after the last question (P-195.3).
 */

export interface AnswerForm {
    /** One question with its controls; `index` counts questions from 0. */
    renderAsk: (block: AskBlock, index: number) => ReactNode;
    /** «Де шукати» and the two buttons, after the last question. */
    footer: ReactNode;
}

/** `**bold**` inside a line; everything else is text. */
function inline(line: string): ReactNode[] {
    const parts = line.split(/(\*\*[^*]+\*\*)/g).filter(Boolean);
    return parts.map((part, index) =>
        part.startsWith('**') && part.endsWith('**') && part.length > 4 ? (
            <strong key={index} className="font-semibold text-ink">
                {part.slice(2, -2)}
            </strong>
        ) : (
            part
        ),
    );
}

export default function AnswerText({ text, form }: { text: string; form?: AnswerForm }) {
    const blocks = parseAnswer(text);
    const lastAsk = blocks.map((block) => block.kind).lastIndexOf('ask');
    let asked = 0;
    return (
        <div className="flex flex-col gap-3 text-base leading-relaxed text-ink">
            {blocks.map((block, index) => {
                if (block.kind === 'ask') {
                    const number = asked++;
                    const drawn = form ? (
                        form.renderAsk(block, number)
                    ) : (
                        <div className="flex flex-col gap-1">
                            <p className="m-0 font-semibold">{inline(block.question)}</p>
                            {block.options.length > 0 && (
                                <p className="m-0 text-sm text-ink-muted">
                                    Варіанти: {block.options.join(' | ')}
                                </p>
                            )}
                        </div>
                    );
                    return (
                        <div key={index} className="flex flex-col gap-3">
                            {drawn}
                            {form && index === lastAsk && form.footer}
                        </div>
                    );
                }
                if (block.kind === 'open') {
                    return (
                        <Link
                            key={index}
                            to={block.path}
                            className="inline-flex w-fit items-center rounded-md border border-line bg-surface px-3 py-2 text-sm font-semibold text-accent hover:border-accent"
                        >
                            Відкрити: {block.label}
                        </Link>
                    );
                }
                if (block.kind === 'steps') {
                    return (
                        <ol key={index} className="m-0 flex list-decimal flex-col gap-1 pl-6">
                            {block.items.map((item, at) => (
                                <li key={at}>{inline(item)}</li>
                            ))}
                        </ol>
                    );
                }
                return (
                    <p key={index} className="m-0">
                        {block.lines.map((line, at) => (
                            <span key={at}>
                                {at > 0 && <br />}
                                {inline(line)}
                            </span>
                        ))}
                    </p>
                );
            })}
        </div>
    );
}
