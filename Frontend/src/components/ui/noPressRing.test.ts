import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative, resolve } from 'node:path';

import ts from 'typescript';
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

/** The controls that are pressed, not typed into: the same list as in index.css. */
const PRESSED = /^(?:checkbox|radio|range|button|submit|reset|file|color)$/;

/** Every field a person types into, with its class; a constant of the same file is read too. */
function typedFields(name: string, text: string) {
    const source = ts.createSourceFile(name, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
    const constants = new Map<string, string>();
    const fields: { at: string; classes: string }[] = [];
    const collect = (node: ts.Node): void => {
        if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && node.initializer) {
            constants.set(node.name.text, node.initializer.getText());
        }
        ts.forEachChild(node, collect);
    };
    const visit = (node: ts.Node): void => {
        if (
            (ts.isJsxSelfClosingElement(node) || ts.isJsxOpeningElement(node)) &&
            /^(?:input|textarea)$/.test(node.tagName.getText())
        ) {
            const attribute = (wanted: string) =>
                node.attributes.properties.find(
                    (p): p is ts.JsxAttribute =>
                        ts.isJsxAttribute(p) && p.name.getText() === wanted,
                )?.initializer;
            const type = attribute('type');
            const written = attribute('className')?.getText() ?? '';
            if (!(type && ts.isStringLiteral(type) && PRESSED.test(type.text))) {
                const named = [...written.matchAll(/[A-Za-z_$][\w$]*/g)].map(
                    ([word]) => constants.get(word) ?? '',
                );
                const line = source.getLineAndCharacterOfPosition(node.getStart()).line + 1;
                fields.push({ at: `${name}:${line}`, classes: [written, ...named].join(' ') });
            }
        }
        ts.forEachChild(node, visit);
    };
    collect(source);
    visit(source);
    return fields;
}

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

    it('a field you type into draws no ring of its own', () => {
        // Its own utility outranks the rule in index.css, and a tapped field
        // counts as keyboard focus, so the ring came back with every tap.
        const ring = /\bfocus-visible:(?:outline(?!-none\b)|ring(?!-0\b))/;
        const found = files
            .filter(({ text }) => /<(?:input|textarea)\b/.test(text) && ring.test(text))
            .flatMap(({ name, text }) => typedFields(name, text))
            .filter(({ classes }) => ring.test(classes))
            .map(({ at }) => at);
        expect(found).toEqual([]);
    });
});
