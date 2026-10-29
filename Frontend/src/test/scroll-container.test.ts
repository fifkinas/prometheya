// @vitest-environment node
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * The page has exactly one scroll container, and it is `<html>`.
 *
 * This guards a rule that is invisible in every component test, because jsdom
 * does no layout: `overflow-y: scroll` on `#root` makes it a scroll container,
 * and `position: sticky` then resolves against a box that never scrolls — so
 * it sticks to nothing. That is how the sidebar footer stopped staying in the
 * corner it was written to stay in — the owner, 21.08.2026:
 * «панель бригадира, имя и выйти должно листаться вместе со мной».
 * Nothing failed: the classes were right, the rule two files away was not.
 *
 * The same applies to any wrapper anybody adds above `AppShell` later, which
 * is why this reads the stylesheet rather than one selector.
 */

const CSS = resolve(process.cwd(), 'src/index.css');

/** `html { … }` and `html, body, #root { … }` are both selector lists. */
function blocksTargeting(css: string, selector: string): string[] {
    const blocks: string[] = [];
    // Comments first: a rule's selector is whatever text precedes its brace,
    // and this stylesheet explains most of its rules in the lines just above
    // them — so an unstripped `/* … */ html` matches no selector at all.
    const source = css.replace(/\/\*[\s\S]*?\*\//g, '');
    const pattern = /([^{}]+)\{([^{}]*)\}/g;
    let match = pattern.exec(source);
    while (match !== null) {
        const selectors = (match[1] ?? '').split(',').map((part) => part.trim());
        if (selectors.includes(selector)) blocks.push(match[2] ?? '');
        match = pattern.exec(source);
    }
    return blocks;
}

describe('the page scrolls in one place', () => {
    const css = readFileSync(CSS, 'utf8');

    it.each(['body', '#root'])('%s is not a scroll container', (selector) => {
        const blocks = blocksTargeting(css, selector);
        // Without this the whole assertion is vacuous: a parser that finds no
        // block passes a loop over no blocks, and the rule comes back unseen.
        expect(blocks.length).toBeGreaterThan(0);
        for (const block of blocks) {
            expect(block).not.toMatch(/overflow(-x|-y)?\s*:/);
        }
    });

    it('html keeps the scrollbar gutter, so a longer page does not shift the layout', () => {
        const declarations = blocksTargeting(css, 'html').join('\n');
        expect(declarations).toMatch(/overflow-y\s*:\s*scroll/);
    });

    it('the kiosk screens are the one exception, and it lives on <html> («СК-17»)', () => {
        // /station* and /tablet are laid out to exactly the viewport and must
        // neither scroll nor pinch-zoom; kioskViewport.ts adds the class there
        // and only there. The exception still sits on <html>, so body and
        // #root stay plain boxes either way.
        const kiosk = blocksTargeting(css, 'html.kiosk').join('\n');
        expect(kiosk).toMatch(/overflow\s*:\s*hidden/);
        expect(kiosk).toMatch(/touch-action\s*:\s*none/);
        expect(kiosk).toMatch(/overscroll-behavior\s*:\s*none/);
        // A dialog's own scroll box must still move under a finger.
        const dialog = blocksTargeting(css, "html.kiosk [role='dialog']").join('\n');
        expect(dialog).toMatch(/touch-action\s*:\s*pan-y/);
    });
});
