// @vitest-environment node
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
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
