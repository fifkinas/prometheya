import { z } from 'zod';

/**
 * The colour a battery is drawn in («Ж-8»), the browser's twin of
 * `Backend/core/battery_colors.py`.
 *
 * The server sends the computed pair on every battery payload, so a screen
 * normally just paints `color`. This mirror exists for the one place the pair
 * has to change before the server has answered: the colour editor's live
 * preview, where a director drags the picker and the cards' shades follow.
 *
 * The rule: a card's own colour wins; else the group colour, darkened one step
 * per revision above 01 (HSL lightness − 0.08 per step, never below 0.16 and
 * never lighter than the group, at most three steps); the text is white on a
 * fill whose WCAG relative luminance is under 0.35, the ink `#111111`
 * otherwise; nothing to colour is null. `battery_colors.fixture.json` is a
 * byte-identical copy of the backend's fixture, and both suites run it.
 *
 * Rounding is half-up (`Math.floor(x + 0.5)`) on both sides.
 */

export const BatteryColorSchema = z.object({
    bg: z.string(),
    fg: z.string(),
});
export type BatteryColor = z.infer<typeof BatteryColorSchema>;

export const HEX = /^#[0-9a-f]{6}$/;
export const STEP = 0.08;
export const FLOOR = 0.16;
export const MAX_STEPS = 3;
export const DARK_FILL = 0.35;
export const WHITE = '#ffffff';
export const INK = '#111111';

type Rgb = [number, number, number];

const rgb = (color: string): Rgb => [
    parseInt(color.slice(1, 3), 16) / 255,
    parseInt(color.slice(3, 5), 16) / 255,
    parseInt(color.slice(5, 7), 16) / 255,
];

const hex = ([r, g, b]: Rgb): string =>
    '#' +
    [r, g, b]
        .map((c) =>
            Math.min(255, Math.max(0, Math.floor(c * 255 + 0.5)))
                .toString(16)
                .padStart(2, '0'),
        )
        .join('');

function toHsl([r, g, b]: Rgb): [number, number, number] {
    const high = Math.max(r, g, b);
    const low = Math.min(r, g, b);
    const lightness = (high + low) / 2;
    if (high === low) return [0, 0, lightness];
    const spread = high - low;
    const saturation = lightness > 0.5 ? spread / (2 - high - low) : spread / (high + low);
    let hue: number;
    if (high === r) hue = (g - b) / spread + (g < b ? 6 : 0);
    else if (high === g) hue = (b - r) / spread + 2;
    else hue = (r - g) / spread + 4;
    return [hue / 6, saturation, lightness];
}

function channel(p: number, q: number, t: number): number {
    if (t < 0) t += 1;
    if (t > 1) t -= 1;
    if (t < 1 / 6) return p + (q - p) * 6 * t;
    if (t < 1 / 2) return q;
    if (t < 2 / 3) return p + (q - p) * (2 / 3 - t) * 6;
    return p;
}

function fromHsl(hue: number, saturation: number, lightness: number): Rgb {
    if (saturation === 0) return [lightness, lightness, lightness];
    const q =
        lightness < 0.5
            ? lightness * (1 + saturation)
            : lightness + saturation - lightness * saturation;
    const p = 2 * lightness - q;
    return [channel(p, q, hue + 1 / 3), channel(p, q, hue), channel(p, q, hue - 1 / 3)];
}

/** The group colour as revision `revision` of a model wears it. */
export function shade(color: string, revision: number | null | undefined): string {
    const steps = Math.min(MAX_STEPS, Math.max(0, (revision || 1) - 1));
    if (steps === 0) return color;
    const [hue, saturation, lightness] = toHsl(rgb(color));
    const darker = Math.min(lightness, Math.max(lightness - STEP * steps, FLOOR));
    return hex(fromHsl(hue, saturation, darker));
}

const linear = (c: number): number => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);

/** WCAG 2 relative luminance of a `#rrggbb` fill. */
export function luminance(color: string): number {
    const [r, g, b] = rgb(color);
    return 0.2126 * linear(r) + 0.7152 * linear(g) + 0.0722 * linear(b);
}

/** White on a dark fill, the ink on a pale one. */
export const textOn = (color: string): string => (luminance(color) < DARK_FILL ? WHITE : INK);

/** `{bg, fg}` for one card, or null when nothing colours it. */
export function effectiveColor(
    groupColor: string | null | undefined,
    override: string | null | undefined,
    revision: number | null | undefined,
): BatteryColor | null {
    let fill: string;
    if (override) fill = override.toLowerCase();
    else if (groupColor) fill = shade(groupColor.toLowerCase(), revision);
    else return null;
    return { bg: fill, fg: textOn(fill) };
}
