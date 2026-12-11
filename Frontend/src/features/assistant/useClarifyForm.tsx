import { useId, useState } from 'react';

import type { AssistantSource } from '@/api/assistant.api';
import { Button } from '@/components/ui';

import type { AnswerForm } from './AnswerText';
import { answersMessage, NO_CLARIFYING, type AskBlock } from './answerBlocks';
import { SourcePicker, WEB_HINT } from './ClarifyForm';

/**
 * The clarifying round («ПМ-2d», P-198 D1): the model still writes every
 * question of the round in one answer (P-195 decision 2), and the screen
 * asks them one at a time. A press costs no wait and no request: the next
 * question is already here.
 *
 * The step: the counter, the question, its ready answers as buttons one
 * under another (a press is the answer and moves on), «Уточнити вручну» for
 * an own answer, and a quiet row «Назад», «Пропустити» and
 * «Досить питань, відповідайте». Above it every answered question is one
 * line with «Змінити». After the last question: «Де шукати» while the
 * search is on and «Отримати відповідь». Nothing leaves before that press
 * or the quiet «Досить питань, відповідайте», so a wrong press stays
 * mendable; the message is the same one `answersMessage` always built, or
 * `NO_CLARIFYING` when nothing was answered.
 *
 * The answers and the place live here and are dropped only when the
 * conversation moves on: a refused message leaves both as they were
 * (invariant 29).
 */

interface Round {
    /** One per question by index; `undefined` is skipped or not reached. */
    answers: (string | undefined)[];
    /** The question on the screen; `asks.length` is the closing step. */
    at: number;
    /** The furthest question reached: an answer given on the way back returns here. */
    reach: number;
    /** «Уточнити вручну» is open. */
    manual: boolean;
    /** The text of the open field. */
    draft: string;
    /**
     * A press has moved the round, so the new step takes the focus. False on
     * the first paint: an answer that arrives must not pull the caret out of
     * the composer.
     */
    moved: boolean;
}

const START: Round = { answers: [], at: 0, reach: 0, manual: false, draft: '', moved: false };

const FIELD =
    'h-11 w-full rounded-md border border-line bg-surface px-3 text-sm text-ink outline-none focus:border-accent md:max-w-md';

// A ready answer may run to two lines on a phone: the height grows with
// it, and the text keeps one left edge down the column.
const READY = 'h-auto min-h-11 justify-start py-2 text-left';

/**
 * The round's state and the one node `AnswerText` draws where the last
 * question stands.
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
    const [round, setRound] = useState<Round>(START);
    const questionId = useId();
    const fieldId = useId();
    const total = asks.length;
    const { answers, at, reach, manual, draft, moved } = round;

    /** Opens question `to`; an own answer given there before is put back in the field. */
    const go = (to: number, list: (string | undefined)[], furthest: number) => {
        const given = list[to];
        const own = given !== undefined && !(asks[to]?.options ?? []).includes(given);
        setRound({
            answers: list,
            at: to,
            reach: furthest,
            manual: own,
            draft: own ? given : '',
            moved: true,
        });
    };

    /** The answer to the question on the screen (none for «Пропустити»), then onwards. */
    const record = (value: string | undefined) => {
        const list = [...answers];
        list[at] = value;
        const next = Math.max(reach, at + 1);
        go(next, list, next);
    };

    /**
     * What is answered, in question order. A text typed into the open field
     * counts even before «Далі»: «Досить питань, відповідайте» means send
     * what I gave.
     */
    const given = (): (string | undefined)[] => {
        const list = asks.map((_ask, index) => answers[index]?.trim() || undefined);
        if (at < total && manual && draft.trim()) list[at] = draft.trim();
        return list;
    };

    const send = () => {
        const list = given();
        onSend(
            list.some((answer) => answer !== undefined)
                ? answersMessage(asks, list)
                : NO_CLARIFYING,
        );
    };

    /** «Далі», or Enter in the field: the own answer, then onwards. */
    const submitOwn = () => {
        const text = draft.trim();
        if (!text || busy) return;
        record(text);
    };

    const lines = asks
        .map((ask, index) => ({ ask, index, answer: answers[index] }))
        .filter(({ index, answer }) => index !== at && answer !== undefined && answer !== '');

    const ask = asks[at];

    const step = ask && (
        // Keyed by the question: the new step mounts, and its first control
        // takes the focus through autoFocus once a press has moved the round.
        <div key={at} className="flex flex-col gap-3">
            <div className="flex flex-col gap-1">
                <p className="m-0 text-sm text-ink-muted">{`Питання ${at + 1} з ${total}`}</p>
                <p id={questionId} className="m-0 font-semibold text-ink">
                    {ask.question}
                </p>
            </div>
            <div
                role="group"
                aria-labelledby={questionId}
                className="flex flex-col gap-2 md:items-start"
            >
                {ask.options.map((option, index) => (
                    <Button
                        key={index}
                        variant="secondary"
                        className={READY}
                        autoFocus={moved && !manual && index === 0}
                        disabled={busy}
                        onClick={() => record(option)}
                    >
                        {option}
                    </Button>
                ))}
                {!manual && (
                    <Button
                        variant="secondary"
                        className={READY}
                        autoFocus={moved && ask.options.length === 0}
                        disabled={busy}
                        onClick={() => setRound({ ...round, manual: true, moved: true })}
                    >
                        Уточнити вручну
                    </Button>
                )}
            </div>
            {manual && (
                <form
                    className="flex flex-col gap-2"
                    onSubmit={(event) => {
                        event.preventDefault();
                        submitOwn();
                    }}
                >
                    <label htmlFor={fieldId} className="text-sm text-ink-muted">
                        Ваша відповідь
                    </label>
                    <div className="flex flex-col gap-2 md:flex-row md:items-center">
                        <input
                            id={fieldId}
                            type="text"
                            value={draft}
                            onChange={(event) => setRound({ ...round, draft: event.target.value })}
                            maxLength={200}
                            disabled={busy}
                            autoFocus={moved}
                            className={FIELD}
                        />
                        <Button type="submit" disabled={!draft.trim() || busy}>
                            Далі
                        </Button>
                    </div>
                </form>
            )}
            <div className="flex flex-wrap gap-1">
                {at > 0 && (
                    <Button
                        variant="ghost"
                        size="sm"
                        disabled={busy}
                        onClick={() => go(at - 1, answers, reach)}
                    >
                        Назад
                    </Button>
                )}
                <Button variant="ghost" size="sm" disabled={busy} onClick={() => record(undefined)}>
                    Пропустити
                </Button>
                <Button variant="ghost" size="sm" disabled={busy} onClick={send}>
                    Досить питань, відповідайте
                </Button>
            </div>
        </div>
    );

    const closing = !ask && (
        <div className="flex flex-col gap-3">
            {searchOn && <SourcePicker value={source} onChange={onSource} disabled={busy} />}
            {searchOn && source === 'web' && (
                <p className="m-0 text-xs text-ink-muted">{WEB_HINT}</p>
            )}
            <div className="flex flex-wrap gap-2">
                <Button autoFocus={moved} disabled={busy} onClick={send}>
                    Отримати відповідь
                </Button>
            </div>
        </div>
    );

    const roundNode = (
        <div className="flex flex-col gap-4 border-t border-line pt-3">
            {lines.length > 0 && (
                <ul className="m-0 flex list-none flex-col gap-1 p-0 text-sm">
                    {lines.map(({ ask: line, index, answer }) => (
                        <li key={index} className="flex items-center justify-between gap-3">
                            <span className="min-w-0">
                                <span className="text-ink-muted">{line.question}</span>{' '}
                                <span className="text-ink">{answer}</span>
                            </span>
                            <Button
                                variant="ghost"
                                size="sm"
                                aria-label={`Змінити відповідь на питання ${index + 1}`}
                                disabled={busy}
                                onClick={() => go(index, answers, reach)}
                            >
                                Змінити
                            </Button>
                        </li>
                    ))}
                </ul>
            )}
            {step}
            {closing}
            {refusal && (
                <p role="alert" className="m-0 text-sm text-danger">
                    {refusal}
                </p>
            )}
        </div>
    );

    return { round: roundNode };
}
