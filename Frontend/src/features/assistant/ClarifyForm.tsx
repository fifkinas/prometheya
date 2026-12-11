import { useState, type ReactNode } from 'react';

import type { AssistantSource } from '@/api/assistant.api';
import { Button } from '@/components/ui';

import type { AnswerForm } from './AnswerText';
import { answersMessage, NO_CLARIFYING, type AskBlock } from './answerBlocks';

/**
 * The question form («ПМ-2b», P-195.3): the clarifying questions of the last
 * answer as toggle chips, one per question, each with a short field «Своя
 * відповідь»; «Де шукати» under the last question while the search is on;
 * «Надіслати відповіді» (once one question is answered) and «Відповісти без
 * уточнень». Both send one ordinary question carrying the source.
 *
 * The marks live here and are dropped only when the conversation moves on:
 * a refused message leaves them as they were (invariant 29).
 */

export const SOURCE_LABELS: Record<AssistantSource, string> = {
    panel: 'У панелі',
    web: 'В інтернеті',
};

export const WEB_HINT =
    'З пошуком в інтернеті запит бачить і пошуковий сервіс: не пишіть назв клієнтів, імен і цифр заводу.';

/** «Де шукати»: «У панелі» | «В інтернеті»; drawn only while the search is on. */
export function SourcePicker({
    value,
    onChange,
    disabled = false,
}: {
    value: AssistantSource;
    onChange: (source: AssistantSource) => void;
    disabled?: boolean;
}) {
    return (
        <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm text-ink-muted">Де шукати</span>
            <div className="flex gap-1" role="group" aria-label="Де шукати">
                {(Object.keys(SOURCE_LABELS) as AssistantSource[]).map((source) => (
                    <Button
                        key={source}
                        size="sm"
                        variant={value === source ? 'secondary' : 'ghost'}
                        aria-pressed={value === source}
                        disabled={disabled}
                        onClick={() => onChange(source)}
                    >
                        {SOURCE_LABELS[source]}
                    </Button>
                ))}
            </div>
        </div>
    );
}

interface Mark {
    chosen?: string | undefined;
    own?: string | undefined;
}

/**
 * The form's state and its two parts for `AnswerText`: one question with its
 * chips and field, and the footer after the last question.
 */
export function useClarifyForm({
    asks,
    source,
    onSource,
    searchOn,
    busy,
    refusal,
    onSend,
}: {
    asks: AskBlock[];
    source: AssistantSource;
    onSource: (source: AssistantSource) => void;
    searchOn: boolean;
    busy: boolean;
    refusal: string | null;
    onSend: (text: string) => void;
}): AnswerForm {
    const [marks, setMarks] = useState<Mark[]>([]);
    const answerOf = (index: number) =>
        marks[index]?.own?.trim() || marks[index]?.chosen || undefined;
    const answered = asks.some((_ask, index) => answerOf(index) !== undefined);
    const mark = (index: number, next: Mark) =>
        setMarks((was) => {
            const copy = [...was];
            copy[index] = next;
            return copy;
        });

    const renderAsk = (block: AskBlock, index: number): ReactNode => {
        const current = marks[index] ?? {};
        return (
            <fieldset className="m-0 flex flex-col gap-2 border-0 p-0">
                <legend className="mb-1 p-0 font-semibold text-ink">
                    {index + 1}. {block.question}
                </legend>
                <div className="flex flex-wrap items-center gap-2">
                    {block.options.map((option) => (
                        <Button
                            key={option}
                            size="sm"
                            variant={current.chosen === option ? 'secondary' : 'outline'}
                            aria-pressed={current.chosen === option}
                            disabled={busy}
                            onClick={() =>
                                mark(index, {
                                    chosen: current.chosen === option ? undefined : option,
                                })
                            }
                        >
                            {option}
                        </Button>
                    ))}
                    <input
                        type="text"
                        value={current.own ?? ''}
                        onChange={(event) => mark(index, { own: event.target.value })}
                        placeholder="Своя відповідь"
                        aria-label={`Своя відповідь на питання ${index + 1}`}
                        maxLength={200}
                        disabled={busy}
                        className="h-11 min-w-[12rem] flex-1 rounded-md border border-line bg-surface px-3 text-sm text-ink outline-none focus:border-accent md:h-9"
                    />
                </div>
            </fieldset>
        );
    };

    const footer = (
        <div className="flex flex-col gap-3 border-t border-line pt-3">
            {searchOn && <SourcePicker value={source} onChange={onSource} disabled={busy} />}
            {searchOn && source === 'web' && (
                <p className="m-0 text-xs text-ink-muted">{WEB_HINT}</p>
            )}
            <div className="flex flex-wrap gap-2">
                <Button
                    disabled={!answered || busy}
                    onClick={() =>
                        onSend(
                            answersMessage(
                                asks,
                                asks.map((_a, i) => answerOf(i)),
                            ),
                        )
                    }
                >
                    Надіслати відповіді
                </Button>
                <Button variant="secondary" disabled={busy} onClick={() => onSend(NO_CLARIFYING)}>
                    Відповісти без уточнень
                </Button>
            </div>
            {refusal && (
                <p role="alert" className="m-0 text-sm text-danger">
                    {refusal}
                </p>
            )}
        </div>
    );

    return { renderAsk, footer };
}
