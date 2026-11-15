// @vitest-environment node
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { compile } from 'tailwindcss';
import { describe, expect, it } from 'vitest';

/**
 * Checks on the token layer.
 *
 * Walking all nine screens in both themes by eye is a person's job, and it is
 * still ahead. But one class of mistake is catchable mechanically and costs most:
 * a token declared in only one theme. In the other theme the variable then has no
 * value, the colour becomes transparent or inherited, and the text disappears --
 * nothing crashes, the build is green, and a foreman looks at a blank card.
 */

// The file is read from disk rather than imported: what matters is the CSS text
// itself, not what the bundler turns it into.
const css = readFileSync(resolve(process.cwd(), 'src/index.css'), 'utf-8');

/**
 * The body of a theme's rule.
 *
 * The selector is matched from the start of a line deliberately: `[data-theme="dark"]`
 * first appears inside the @custom-variant at the top of the file, and a plain
 * indexOf search would parse that line instead of the token block itself.
 */
function bodyOf(theme: 'dark' | 'light'): string {
    const rule = new RegExp(`^\\[data-theme="${theme}"\\]\\s*\\{`, 'm');
    const match = rule.exec(css);
    if (!match) throw new Error(`У index.css немає блоку [data-theme="${theme}"]`);

    const open = match.index + match[0].length - 1;
    const close = css.indexOf('}', open);
    return css.slice(open, close);
}

function tokensOf(theme: 'dark' | 'light'): Set<string> {
    return new Set([...bodyOf(theme).matchAll(/(--p-[a-z0-9-]+)\s*:/g)].map((m) => m[1] ?? ''));
}

const dark = tokensOf('dark');
const light = tokensOf('light');

describe('the token layer', () => {
    it('the dark theme defines something meaningful', () => {
        expect(dark.size).toBeGreaterThan(15);
    });

    it('the light theme defines exactly the same tokens as the dark one', () => {
        const missingInLight = [...dark].filter((t) => !light.has(t));
        const missingInDark = [...light].filter((t) => !dark.has(t));

        expect(missingInLight, `missing in the light theme: ${missingInLight.join(', ')}`).toEqual(
            [],
        );
        expect(missingInDark, `missing in the dark theme: ${missingInDark.join(', ')}`).toEqual([]);
    });

    it('no token was left with the same value in both themes by mistake', () => {
        // The accent is identical on purpose (the brand amber); the remaining surface
        // and text colours are obliged to differ -- otherwise one of the themes simply
        // has not been drawn.
        const surfaces = ['--p-canvas', '--p-surface', '--p-ink', '--p-line'];

        for (const token of surfaces) {
            const d = valueOf('dark', token);
            const l = valueOf('light', token);
            expect(l, `${token} однаковий в обох темах`).not.toBe(d);
        }
    });

    it('every semantic Tailwind token points at a variable that exists', () => {
        // @theme inline maps --color-* onto var(--p-*). If a variable disappears, the
        // bg-surface utility silently stops producing a colour.
        const themeBlock = css.slice(
            css.indexOf('@theme inline'),
            css.indexOf('/* ====', css.indexOf('@theme inline')),
        );
        const referenced = [...themeBlock.matchAll(/var\((--p-[a-z0-9-]+)\)/g)].map(
            (m) => m[1] ?? '',
        );

        expect(referenced.length).toBeGreaterThan(10);
        for (const token of referenced) {
            expect(dark.has(token), `${token} використовується, але не оголошений`).toBe(true);
        }
    });

    it('no competing :root blocks are left in the project', () => {
        // There used to be three of these -- in App.scss, TabletApp.scss and
        // DirectorDashboard.scss -- and whichever landed last in the cascade won.
        // There is now a single source of truth.
        const rootBlocks = [...css.matchAll(/^:root\b/gm)];
        expect(rootBlocks.length).toBeLessThanOrEqual(1);
    });
});

function valueOf(theme: 'dark' | 'light', token: string): string {
    const match = new RegExp(`${token}\\s*:\\s*([^;]+);`).exec(bodyOf(theme));
    return match?.[1] ? match[1].trim() : '';
}

type Rgb = [number, number, number];

function rgbOf(hex: string): Rgb {
    return [1, 3, 5].map((at) => parseInt(hex.slice(at, at + 2), 16)) as Rgb;
}

/** WCAG 2 contrast. */
function contrast(a: Rgb, b: Rgb): number {
    const luminance = (rgb: Rgb) => {
        const [r, g, bl] = rgb.map((channel) => {
            const c = channel / 255;
            return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
        }) as Rgb;
        return 0.2126 * r + 0.7152 * g + 0.0722 * bl;
    };
    const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x) as [number, number];
    return (hi + 0.05) / (lo + 0.05);
}

/** What `bg-warning/15` paints over a ground. */
function tinted(fill: Rgb, alpha: number, ground: Rgb): Rgb {
    return ground.map((channel, i) => (fill[i] ?? 0) * alpha + channel * (1 - alpha)) as Rgb;
}

describe('the words of a warning', () => {
    const GROUNDS = ['--p-canvas', '--p-surface', '--p-surface-raised', '--p-surface-hover'];
    // Every tint `text-warning` is written on, and the washes a Badge can sit in.
    // `bg-warning/30` is left out: the payments grid's square, which holds no words.
    const ALPHAS = [0, 0.05, 0.08, 0.1, 0.15];

    it.each(['dark', 'light'] as const)('clear 4.5:1 on every ground, %s theme', (theme) => {
        const words = rgbOf(valueOf(theme, '--p-warning-text'));
        const amber = rgbOf(valueOf(theme, '--p-warning'));

        for (const token of GROUNDS) {
            const ground = rgbOf(valueOf(theme, token));
            for (const alpha of ALPHAS) {
                const measured = contrast(words, tinted(amber, alpha, ground));
                expect(measured, `${token} under ${alpha * 100} % amber`).toBeGreaterThanOrEqual(
                    4.5,
                );
            }
        }
    });

    it('take their own value in Tailwind, and the fills stay the amber', async () => {
        // The whole fix rests on Tailwind reading --text-color-* first. An upgrade
        // that stopped would fall back to --color-warning without a word.
        const start = css.indexOf('@theme inline');
        const themeBlock = css.slice(start, css.indexOf('}', start) + 1);
        const compiler = await compile(`${themeBlock}\n@tailwind utilities;`);
        const out = compiler.build(['text-warning', 'bg-warning', 'border-warning']);

        expect(out).toMatch(/\.text-warning\s*\{\s*color:\s*var\(--p-warning-text\);/);
        expect(out).toMatch(/\.bg-warning\s*\{\s*background-color:\s*var\(--p-warning\);/);
        expect(out).toMatch(/\.border-warning\s*\{\s*border-color:\s*var\(--p-warning\);/);
    });
});

describe('the stage colours («ЗВ-2a»)', () => {
    const STAGE_TOKENS = {
        '--p-stage-ready': ['#14ae7a', '#059669'],
        '--p-stage-soldered': ['#c8830b', '#d39a25'],
        '--p-stage-welded': ['#288ded', '#1d5fb5'],
        '--p-stage-assembled': ['#834bb9', '#a975e0'],
    } as const;

    it('every theme block defines the four, at the validated values', () => {
        for (const [token, [dark, light]] of Object.entries(STAGE_TOKENS)) {
            expect(valueOf('dark', token), `${token}, dark`).toBe(dark);
            expect(valueOf('light', token), `${token}, light`).toBe(light);
        }
    });

    it('the paper block takes the light values', () => {
        const start = css.indexOf('@media print');
        const paper = css.slice(start, css.indexOf('}', css.indexOf('{', start) + 1));
        for (const [token, [, light]] of Object.entries(STAGE_TOKENS)) {
            expect(new RegExp(`${token}\\s*:\\s*([^;]+);`).exec(paper)?.[1]?.trim(), token).toBe(
                light,
            );
        }
    });

    it('are not aliases of the chart slots, and Tailwind paints them', async () => {
        for (const token of Object.keys(STAGE_TOKENS)) {
            for (const theme of ['dark', 'light'] as const) {
                expect(valueOf(theme, token)).not.toMatch(/var\(--p-chart/);
            }
        }
        const start = css.indexOf('@theme inline');
        const themeBlock = css.slice(start, css.indexOf('}', start) + 1);
        const compiler = await compile(`${themeBlock}\n@tailwind utilities;`);
        const out = compiler.build(['bg-stage-ready', 'text-stage-assembled']);
        expect(out).toMatch(/\.bg-stage-ready\s*\{\s*background-color:\s*var\(--p-stage-ready\);/);
        expect(out).toMatch(/\.text-stage-assembled\s*\{\s*color:\s*var\(--p-stage-assembled\);/);
    });
});

/** OKLab lightness, 0…1 — the axis «відправлено» and «упаковано» are told apart on. */
function oklabL(hex: string): number {
    const [r, g, b] = rgbOf(hex).map((channel) => {
        const c = channel / 255;
        return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
    }) as Rgb;
    const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
    const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
    const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
    return 0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s;
}

describe('the packing part of the bar («ЗВ-3»)', () => {
    // The dataviz validator's lightness band and chroma floor are for hues; a
    // neutral fails both by design (P-127 §1: no fifth hue), as «відправлено»
    // already does. What a neutral must hold is measured here instead.
    const paperValue = (token: string): string => {
        const start = css.indexOf('@media print');
        const paper = css.slice(start, css.indexOf('}', css.indexOf('{', start) + 1));
        return new RegExp(`${token}\\s*:\\s*([^;]+);`).exec(paper)?.[1]?.trim() ?? '';
    };
    const GROUNDS = {
        dark: (token: string) => valueOf('dark', token),
        light: (token: string) => valueOf('light', token),
        paper: paperValue,
    } as const;

    it.each(['dark', 'light', 'paper'] as const)(
        'stands off the surface, the track and «відправлено», %s',
        (name) => {
            const read = GROUNDS[name];
            const packed = read('--p-stage-packed');
            const shipped = read('--p-ink-subtle');
            expect(packed, name).toMatch(/^#[0-9a-f]{6}$/);
            for (const ground of ['--p-surface', '--p-surface-hover']) {
                const measured = contrast(rgbOf(packed), rgbOf(read(ground)));
                expect(measured, `${name} ${ground}`).toBeGreaterThanOrEqual(3);
            }
            // At the ink end: lighter than «відправлено» on the dark ground, darker on the light ones.
            const towardInk = name === 'dark' ? 1 : -1;
            const step = (oklabL(packed) - oklabL(shipped)) * towardInk;
            expect(step, `${name}: OKLab L step from «відправлено»`).toBeGreaterThanOrEqual(0.15);
            expect(contrast(rgbOf(packed), rgbOf(shipped)), name).toBeGreaterThanOrEqual(2);
        },
    );

    it('Tailwind paints it', async () => {
        const start = css.indexOf('@theme inline');
        const themeBlock = css.slice(start, css.indexOf('}', start) + 1);
        const compiler = await compile(`${themeBlock}\n@tailwind utilities;`);
        const out = compiler.build(['bg-stage-packed']);
        expect(out).toMatch(
            /\.bg-stage-packed\s*\{\s*background-color:\s*var\(--p-stage-packed\);/,
        );
    });
});
