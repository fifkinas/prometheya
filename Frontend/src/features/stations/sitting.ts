import {
    useCallback,
    useEffect,
    useRef,
    useState,
    type Dispatch,
    type SetStateAction,
} from 'react';

import type { ScanEvent, StationView } from '@/api/production.api';
import type { StationFeedback } from './LastScanFeedback';

/**
 * «Р-27r» (P-176 D7): who sits at the table is part of the station screen's
 * identity.
 *
 * On 28.11.2026 person A was refused twice at a table, left it by taking
 * another one, and the tablet went on showing A's working screen with no table
 * code; when person B sat down three minutes later, the tablet played A's red
 * card again. What belonged to A outlived A's sitting. The rule here: every
 * change of the occupant — somebody → nobody, nobody → somebody, A → B —
 * clears what belonged to the previous one (the last scan and its card, the
 * sound and the flash, a pane or a form the person had open). What belongs to
 * the TABLE survives: a label run that is printing, the printer line, the
 * lock.
 *
 * A sitting is the binding itself — the person and the moment they sat — so A
 * who leaves and sits back down is a new sitting too.
 */
export function sittingKey(view: Pick<StationView, 'binding'>): string {
    const { binding } = view;
    return binding ? `${binding.worker_id}@${binding.bound_at}` : '';
}

/**
 * The table's last recorded scan, only while it belongs to the sitting on
 * screen: made by the person sitting now, during this sitting. A free table
 * shows its login code and no person's pack; a table somebody has just taken
 * starts empty rather than with the previous person's name under a pack.
 */
export function scanOfSitting(view: Pick<StationView, 'binding' | 'last_scan'>): ScanEvent | null {
    const { binding, last_scan: scan } = view;
    if (!binding || !scan) return null;
    if (scan.worker_id !== binding.worker_id) return null;
    const scanned = Date.parse(scan.scanned_at);
    const sat = Date.parse(binding.bound_at);
    if (Number.isNaN(scanned) || Number.isNaN(sat)) return null;
    return scanned >= sat ? scan : null;
}

/**
 * Run `reset` while rendering, the moment the sitting changes — React's own
 * pattern for state that follows a prop, so no frame is ever painted with the
 * previous person's state and no effect ever sees it.
 */
export function useSittingReset(sitting: string, reset: () => void): void {
    const [seen, setSeen] = useState(sitting);
    if (seen !== sitting) {
        setSeen(sitting);
        reset();
    }
}

/**
 * A value that was already there when the sitting changed reads as null until
 * a new one replaces it — for state this screen cannot reset itself (the
 * scanner's word about the last burst lives in `useWedgeScanner`).
 */
export function useSinceSitting<T>(sitting: string, value: T | null): T | null {
    const [mark, setMark] = useState<{ sitting: string; stale: T | null }>({
        sitting,
        stale: null,
    });
    if (mark.sitting !== sitting) {
        setMark({ sitting, stale: value });
        return null;
    }
    return value !== null && value === mark.stale ? null : value;
}

export interface PersonFeedback {
    /** The sitting on screen («Р-27r»). */
    sitting: string;
    /** The answer on screen; null from the moment the occupant changes. */
    feedback: StationFeedback | null;
    setFeedback: Dispatch<SetStateAction<StationFeedback | null>>;
    /**
     * Whether an answer to a scan sent under `sentUnder` still belongs on
     * screen: an answer that arrives after its sender left is never shown to
     * the next person.
     */
    isCurrent: (sentUnder: string) => boolean;
}

/**
 * The station's last answer, owned by the sitting it was given under. Every
 * work screen keeps its feedback here, so the four of them follow the same
 * rule without each remembering to.
 */
export function usePersonFeedback(view: Pick<StationView, 'binding'>): PersonFeedback {
    const sitting = sittingKey(view);
    const [feedback, setFeedback] = useState<StationFeedback | null>(null);
    useSittingReset(sitting, () => setFeedback(null));

    // Read only from the answers' callbacks, which run after a commit.
    const current = useRef(sitting);
    useEffect(() => {
        current.current = sitting;
    }, [sitting]);
    const isCurrent = useCallback((sentUnder: string) => current.current === sentUnder, []);

    return { sitting, feedback, setFeedback, isCurrent };
}
