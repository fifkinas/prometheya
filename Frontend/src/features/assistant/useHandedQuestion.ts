import {
    createContext,
    useContext,
    useEffect,
    useState,
    type Dispatch,
    type SetStateAction,
} from 'react';

/** The composer's limit, the same 2000 as the field's `maxLength`. */
export const QUESTION_LIMIT = 2000;

/**
 * A question «Пошук» hands to «Асистент» («ПМ-2f», plan P-199 D4). An object
 * rather than the bare text, so the same words handed twice are two hand-overs.
 */
export interface HandedQuestion {
    text: string;
    /**
     * «ПМ-3» A7: «Продовжити в «Асистенті»» from the search window hands the
     * conversation it started, to be opened; its text is then empty.
     */
    threadId?: number;
}

/** What the panel keeps for the assistant: at most one question, taken once. */
export interface HandedQuestionSlot {
    handed: HandedQuestion | null;
    /** Empties the slot; called by the screen that took the question. */
    take: () => void;
}

/**
 * Held by `PanelApp` in its own state, so the text lives in memory only: never
 * in the address and never in browser storage, because a query typed into the
 * search may be a person's name. Outside the panel there is nothing to take.
 */
export const HandedQuestionContext = createContext<HandedQuestionSlot>({
    handed: null,
    take: () => undefined,
});

/**
 * The field's text with a handed question added: an empty field takes it, a
 * field that holds text keeps it and gets the new text after an empty line.
 * Cut to the field's limit, as typing would be.
 */
export function withHanded(current: string, text: string): string {
    const joined = current.trim() === '' ? text : `${current.trimEnd()}\n\n${text}`;
    return joined.slice(0, QUESTION_LIMIT);
}

/**
 * Puts a handed question into the composer and the caret at its end. Nothing
 * is sent: the question leaves only by the person's own «Запитати» (D1).
 *
 * The text goes into the draft during the render that sees it, so the field
 * already holds it when the effect focuses it; the slot is emptied after the
 * commit, so a remount of the screen finds nothing to take. A screen mounted
 * from another section stands on a new conversation by itself; one already
 * open keeps its conversation, and only the draft changes. A handed
 * conversation («ПМ-3» A7, asked and answered in the search window) is
 * opened through `openThread`, and the draft is left as it was.
 */
export function useHandedQuestion(
    setDraft: Dispatch<SetStateAction<string>>,
    fieldId: string,
    openThread?: (threadId: number) => void,
): void {
    const { handed, take } = useContext(HandedQuestionContext);
    const [placed, setPlaced] = useState<HandedQuestion | null>(null);

    if (handed !== null && handed !== placed) {
        setPlaced(handed);
        if (handed.threadId !== undefined) openThread?.(handed.threadId);
        if (handed.text !== '') setDraft((current) => withHanded(current, handed.text));
    }

    useEffect(() => {
        if (handed !== null) take();
    }, [handed, take]);

    // Keyed by the hand-over alone: a later render of the panel must never
    // pull the caret back into the field.
    useEffect(() => {
        if (placed === null) return;
        const field = document.getElementById(fieldId);
        if (!(field instanceof HTMLTextAreaElement)) return;
        field.focus();
        field.setSelectionRange(field.value.length, field.value.length);
    }, [placed, fieldId]);
}
