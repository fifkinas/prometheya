import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative, resolve } from 'node:path';

import { describe, expect, it } from 'vitest';

/**
 * «Р-27z-9»: the owner, 21.12.2026 - no ring after a press, anywhere. A
 * `focus:` or `focus-within:` utility fires on a click or a tap, so the ring
 * stayed on a pressed card or list until the focus moved away. Rings and
 * pressed-control borders answer the keyboard only (`focus-visible:`,
 * `has-[:focus-visible]:`); a field you type into keeps its border.
 */

const root = resolve(process.cwd(), 'src');

function sources(dir: string): string[] {
    return readdirSync(dir).flatMap((name) => {
        const path = join(dir, name);
        if (statSync(path).isDirectory()) return sources(path);
        return /\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name) ? [path] : [];
    });
}

const files = sources(root).map((path) => ({
    name: relative(root, path).replaceAll('\\', '/'),
    text: readFileSync(path, 'utf-8'),
}));

describe('no ring after a press', () => {
    it('draws no ring or outline from a focus a click can give', () => {
        const found = files.flatMap(({ name, text }) =>
            [
                ...text.matchAll(
                    /\b(?:focus|focus-within):(?:ring-(?!0\b)[\w/[\]-]+|outline-(?!none\b)[\w/[\]-]+|outline\b(?!-))/g,
                ),
            ].map((m) => `${name}: ${m[0]}`),
        );
        expect(found).toEqual([]);
    });

    it('a pressed select does not keep its border lit', () => {
        const found = files.flatMap(({ name, text }) =>
            // An arrow function in onChange puts a «>» before className, so
            // the tag is read up to its first option, not up to the first «>».
            [
                ...text.matchAll(
                    /<select\b(?:(?!<option|<\/select)[\s\S]){0,1500}?className=(?:"[^"]*"|\{[^}]*\})/g,
                ),
            ]
                .filter((m) => /\bfocus:(?:border|ring|outline)-/.test(m[0]))
                .map(() => name),
        );
        expect(found).toEqual([]);
    });

    it('a field you type into keeps its border and loses the outer ring', () => {
        const css = readFileSync(resolve(root, 'index.css'), 'utf-8');
        expect(css).toMatch(/textarea:focus-visible\s*\{\s*outline:\s*none;/);
    });
});
