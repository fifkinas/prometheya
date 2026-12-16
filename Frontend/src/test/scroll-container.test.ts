// @vitest-environment node
import { readdirSync, readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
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
        // And keeps its room while a dialog takes the scrollbar away.
        expect(declarations).toMatch(/scrollbar-gutter\s*:\s*stable/);
    });

    it('a dialog locks the page on <html>, for the screen only', () => {
        // Modal.tsx adds the class with the first dialog and takes it off with
        // the last. The lock is `overflow`, so it lives where the scroll lives:
        // on <body> it made <body> a scroll container that never scrolls, and
        // the panel's header and side menu rode away with a scrolled page
        // (the owner, 16.12.2026).
        const lock = blocksTargeting(css, 'html.dialog-open').join('\n');
        expect(lock).toMatch(/overflow-y\s*:\s*hidden/);
        // Inside `@media screen`: a page printed with a dialog open prints whole.
        const source = css.replace(/\/\*[\s\S]*?\*\//g, '');
        expect(source).toMatch(/@media\s+screen\s*\{\s*html\.dialog-open\s*\{/);
    });

    it('no source file writes an overflow on <body>', () => {
        // The stylesheet is half of the rule; an inline style written by a
        // component is the other half, and the one that shipped.
        const SRC = resolve(process.cwd(), 'src');
        const offenders: string[] = [];
        const walk = (dir: string) => {
            for (const entry of readdirSync(dir, { withFileTypes: true })) {
                const full = join(dir, entry.name);
                if (entry.isDirectory()) {
                    if (entry.name !== 'test') walk(full);
                } else if (
                    /\.(ts|tsx)$/.test(entry.name) &&
                    !/\.test\.(ts|tsx)$/.test(entry.name)
                ) {
                    if (
                        /body\.style\.overflow|body\.style\.setProperty\(\s*['"]overflow/.test(
                            readFileSync(full, 'utf8'),
                        )
                    ) {
                        offenders.push(full);
                    }
                }
            }
        };
        walk(SRC);
        expect(offenders).toEqual([]);
    });

    it('the kiosk screens are the one exception, and it lives on <html> («СК-17»)', () => {
        // /station* is laid out to exactly the viewport and must
        // neither scroll nor pinch-zoom; kioskViewport.ts adds the class there
        // and only there. The exception still sits on <html>, so body and
        // #root stay plain boxes either way.
        const kiosk = blocksTargeting(css, 'html.kiosk').join('\n');
        expect(kiosk).toMatch(/overflow\s*:\s*hidden/);
        expect(kiosk).toMatch(/touch-action\s*:\s*none/);
        expect(kiosk).toMatch(/overscroll-behavior\s*:\s*none/);
        // The kiosk never had a scrollbar; `html`'s gutter would carve one
        // out of a screen measured to the pixel.
        expect(kiosk).toMatch(/scrollbar-gutter\s*:\s*auto/);
        // A dialog's own scroll box must still move under a finger.
        const dialog = blocksTargeting(css, "html.kiosk [role='dialog']").join('\n');
        expect(dialog).toMatch(/touch-action\s*:\s*pan-y/);
    });
});
