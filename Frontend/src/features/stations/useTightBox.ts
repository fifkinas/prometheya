import { useEffect, useRef, useState, type RefObject } from 'react';

/**
 * How far the content of a short box has given way: 0 — whole; 1 — the
 * first thing gave way; 2 — the second one too.
 */
export type GiveWay = 0 | 1 | 2;

/**
 * «Р-27s» (P-176 D8): how far the box's content must give way to fit.
 *
 * The last-scan block is one column of rows that must never lie on one
 * another. When the column is short — the finished run card above it, a
 * 1024 × 600 panel, a refusal strip on top — the tile gives way in the order
 * P-110…P-116 set: first the name shortens to the surname (step 1), then the
 * article is cut to one line with «…» (step 2). This hook says how far; the
 * box itself clips, so whatever still does not fit is cut at the box's own
 * edge, never drawn over the run's batch line below it.
 *
 * A step is taken while the content overflows, one per observation, and
 * they are all given back only when the box has grown to the height the whole
 * content needed — so it never flips back and forth between two renders.
 * Without `ResizeObserver` (jsdom) the box counts as roomy.
 */
export function useTightBox(box: RefObject<HTMLElement | null>): GiveWay {
    /** The step reached, and the height the whole content needed when the first was taken. */
    const [fit, setFit] = useState<{ step: GiveWay; need: number }>({ step: 0, need: 0 });
    const observer = useRef<ResizeObserver | null>(null);

    useEffect(() => {
        if (typeof ResizeObserver === 'undefined') return undefined;
        const watch = new ResizeObserver(() => {
            const element = box.current;
            if (!element) return;
            const { scrollHeight, clientHeight } = element;
            setFit((previous) => {
                if (scrollHeight > clientHeight + 1 && previous.step < 2) {
                    return {
                        step: previous.step === 0 ? 1 : 2,
                        need: previous.step === 0 ? scrollHeight : previous.need,
                    };
                }
                if (previous.step > 0 && clientHeight >= previous.need) return { step: 0, need: 0 };
                return previous;
            });
        });
        observer.current = watch;
        return () => {
            watch.disconnect();
            observer.current = null;
        };
    }, [box]);

    // After every render: the box, and whatever stands in it now — a new
    // tile or a refusal strip changes the content's height, not the box's.
    // The box is observed afresh, which reports it once more: a step that
    // changed nothing of this content (no name to shorten) is followed by the
    // next one rather than waiting for a resize that never comes.
    useEffect(() => {
        const watch = observer.current;
        const element = box.current;
        if (!watch || !element) return;
        watch.unobserve(element);
        watch.observe(element);
        for (const child of Array.from(element.children)) watch.observe(child);
    });

    return fit.step;
}

/** «Р-27s»: the surname of a name stored «Прізвище Ім'я По батькові». */
export function surnameOf(fullName: string): string {
    return fullName.trim().split(/\s+/)[0] ?? fullName;
}
