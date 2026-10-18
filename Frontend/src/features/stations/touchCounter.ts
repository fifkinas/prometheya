/**
 * The pilot's touch count («Т-6a», 18.10.2026): how often the station screen is
 * touched, per table and shift, so that after the pilot the owner can say
 * where a monitor earns its place and where the phone does the work.
 *
 * What counts is `pointerdown` on the document — a finger on the tablet and a
 * mouse click on a PC alike. `pointermove` never (a hand resting on the glass
 * is not a touch), the keyboard never, and so never the scanner: the wedge
 * types, it does not point.
 *
 * Listened to in the capture phase, so a button that stops its event's
 * propagation is still counted. The count lives in memory since the last beat;
 * the beat takes it and the counter starts again from zero — a beat that does
 * not arrive loses its delta, which a measurement can afford. When the last
 * beat stops (the page moved to another table), the count is dropped: those
 * touches were the old table's, and no beat will report them for it.
 */

let count = 0;
let users = 0;

function onPointerDown(): void {
    count += 1;
}

/** Start counting; the returned function stops this user's share of it. */
export function startTouchCounter(): () => void {
    if (users === 0) {
        document.addEventListener('pointerdown', onPointerDown, { capture: true, passive: true });
    }
    users += 1;
    let stopped = false;
    return () => {
        if (stopped) return;
        stopped = true;
        users -= 1;
        if (users === 0) {
            document.removeEventListener('pointerdown', onPointerDown, { capture: true });
            count = 0;
        }
    };
}

/** The touches since the previous take; the counter is zero after it. */
export function takeTouches(): number {
    const taken = count;
    count = 0;
    return taken;
}
