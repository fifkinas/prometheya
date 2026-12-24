import { useEffect, useRef, useState, type PointerEvent } from 'react';

import type { ModelTurn } from '@/features/catalog-media/ModelViewer';

/** Under this a press is a tap and opens the whole screen; over it, a drag. */
export const TAP_SLOP_PX = 8;

interface Press {
    id: number;
    startX: number;
    startY: number;
    lastX: number;
    /** Undecided until the finger has travelled `TAP_SLOP_PX`, then for good. */
    course: 'undecided' | 'turning' | 'elsewhere';
}

interface DragToTurn {
    /** Spread on the button that covers the picture. */
    handlers: {
        onPointerDown: (event: PointerEvent<HTMLElement>) => void;
        onPointerMove: (event: PointerEvent<HTMLElement>) => void;
        onPointerUp: (event: PointerEvent<HTMLElement>) => void;
        onPointerCancel: (event: PointerEvent<HTMLElement>) => void;
    };
    /**
     * Whether the click that just arrived ends a drag rather than a tap. A
     * click from the keyboard (`detail` 0) is always a press.
     */
    endsDrag: (detail: number) => boolean;
}

/**
 * A finger on a card's model («Р-27z-3»): sideways it turns the model in
 * place, up and down it is the list's (`touch-pan-y` on the same button), and
 * a press that moved less than `TAP_SLOP_PX` is a tap.
 *
 * The course is settled once, by the direction of the first eight pixels: a
 * turn that drifts down does not start to scroll, and a scroll that drifts
 * sideways never turns the model.
 */
export function useDragToTurn(
    enabled: boolean,
    turn: ModelTurn | null,
    onStart: () => void,
): DragToTurn {
    const press = useRef<Press | null>(null);
    const dragged = useRef(false);

    const end = (event: PointerEvent<HTMLElement>) => {
        if (press.current?.id === event.pointerId) press.current = null;
    };
    return {
        handlers: {
            onPointerDown: (event) => {
                if (!enabled) return;
                // A second finger changes nothing about the first one's course; a
                // first finger always starts afresh, so a press whose end never
                // arrived cannot leave the card deaf.
                if (press.current && !event.isPrimary) return;
                dragged.current = false;
                press.current = {
                    id: event.pointerId,
                    startX: event.clientX,
                    startY: event.clientY,
                    lastX: event.clientX,
                    course: 'undecided',
                };
            },
            onPointerMove: (event) => {
                const current = press.current;
                if (current?.id !== event.pointerId) return;
                if (event.pointerType === 'mouse' && event.buttons === 0) {
                    // Let go outside the picture before it was a drag: nothing
                    // held the pointer, so its end never arrived here.
                    press.current = null;
                    return;
                }
                if (current.course === 'undecided') {
                    const across = Math.abs(event.clientX - current.startX);
                    const along = Math.abs(event.clientY - current.startY);
                    if (Math.hypot(across, along) < TAP_SLOP_PX) return;
                    dragged.current = true;
                    current.course = across > along ? 'turning' : 'elsewhere';
                    if (current.course === 'turning') {
                        // The finger may leave the small picture and still turn it.
                        event.currentTarget.setPointerCapture?.(event.pointerId);
                        onStart();
                    }
                }
                if (current.course !== 'turning') return;
                turn?.turnBy(event.clientX - current.lastX);
                current.lastX = event.clientX;
            },
            onPointerUp: end,
            onPointerCancel: end,
        },
        endsDrag: (detail) => {
            const ends = detail !== 0 && dragged.current;
            dragged.current = false;
            return ends;
        },
    };
}

type Listener = (turning: symbol) => void;
const cards = new Set<Listener>();

interface OneLiveModel {
    /** Another card's model was turned: this one is back to its picture. */
    parked: boolean;
    /** This card is the live one from now on; every other goes to its picture. */
    claim: () => void;
}

/**
 * One turned model at a time: a tablet has memory for one WebGL scene that a
 * hand keeps working. When another card starts to turn, this one gives its
 * scene up and shows its picture; a drag or a press takes it back, and so does
 * a new value of `freshOn` (the next scan's answer).
 */
export function useOneLiveModel(freshOn: unknown): OneLiveModel {
    const [self] = useState(() => Symbol('card'));
    const [parked, setParked] = useState(false);
    const [seen, setSeen] = useState(freshOn);
    if (seen !== freshOn) {
        setSeen(freshOn);
        setParked(false);
    }
    useEffect(() => {
        const listener: Listener = (turning) => setParked(turning !== self);
        cards.add(listener);
        return () => {
            cards.delete(listener);
        };
    }, [self]);
    return {
        parked,
        claim: () => {
            for (const listener of cards) listener(self);
        },
    };
}
