/**
 * How long a layer stays on screen after it was closed («Р-27i» pass i-2,
 * sentence 3 of «Рух»: a layer leaves faster than it came).
 *
 * The exit itself is CSS (`.dialog-out`, `.drawer-out`, `.toast-out` in
 * `index.css`); these are the milliseconds after which the component unmounts
 * what is leaving. They must equal the stylesheet's durations — shorter cuts
 * the exit off mid-way, longer holds a finished, invisible layer — and
 * `layerMotion.test.ts` reads `index.css` to hold them equal.
 *
 * Closing is closed: a layer in its closing state is out of `dialogStack`,
 * `inert` and hidden from the accessibility tree, so focus, the keyboard and
 * the page beneath are back the moment the close was asked for.
 */
export const LAYER_EXIT_MS = {
    /** A dialog of any placement but `side`: `--dur-leave`. */
    dialog: 140,
    /** The drawer (`placement="side"`): `--dur-2`. */
    drawer: 200,
    /** A notification: `--dur-leave-toast`. */
    toast: 160,
} as const;
