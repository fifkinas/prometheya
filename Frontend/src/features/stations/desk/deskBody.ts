/**
 * «Р-27w-1» (P-217 W5): what the desk's body shows — the first that holds.
 *
 * 1. an open print run (the run card, today's component, or «Вийшли не всі»);
 * 2. a refused scan's card (today's, for 8 s or until a touch, P-163);
 * 3. the product the person picked (picture 03);
 * 4. a pane the person opened: the products (04), «Передрукувати» in today's
 *    form, «Брак» (06), «Мій день» (13), «Змінити людину»;
 * 5. at rest: the last batch while it has labels not yet scanned (05), unless
 *    «До замовлень» was pressed since; otherwise the orders (01/02).
 *
 * An accepted scan is the flash and then this order again: it names no state
 * of its own.
 */

export type DeskPane = 'products' | 'reprint' | 'defect' | 'day' | 'person';

export type DeskBody = 'run' | 'refusal' | 'product' | DeskPane | 'after-print' | 'orders';

export interface DeskState {
    /** A run prints or waits for its decision, or «Вийшли не всі» is open on it. */
    runOpen: boolean;
    /** A refused scan is still being held on the glass. */
    refusalHeld: boolean;
    /** A product is picked and its card is open. */
    product: boolean;
    pane: DeskPane | null;
    /** The table's last batch still has labels nobody scanned. */
    batchWaiting: boolean;
    /** «До замовлень» on the batch, until the next print or scan. */
    restOnOrders: boolean;
}

export function deskBody(state: DeskState): DeskBody {
    if (state.runOpen) return 'run';
    if (state.refusalHeld) return 'refusal';
    if (state.product) return 'product';
    if (state.pane) return state.pane;
    if (state.batchWaiting && !state.restOnOrders) return 'after-print';
    return 'orders';
}
