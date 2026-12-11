// @vitest-environment node
import { existsSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

import type { OpenSection } from '@/features/panel/sections';

import { assistantShown, panelRoutes, routeTarget, withAssistant } from './assistantRoutes';

const BACKEND = resolve(process.cwd(), '../Backend');
const ROUTES_FILE = resolve(BACKEND, 'data/assistant/routes.json');

// The CI gate runs from a full clone; a container that mounts `Frontend/`
// alone has no backend to compare with, and says so by the test's name.
describe.skipIf(!existsSync(BACKEND))('Backend/data/assistant/routes.json', () => {
    it('is the map derived from sections.ts, byte for byte', () => {
        const expected = `${JSON.stringify(panelRoutes(), null, 4)}\n`;
        const actual = existsSync(ROUTES_FILE) ? readFileSync(ROUTES_FILE, 'utf-8') : '';
        // On a failure, write `expected` into the file: the server's prompt and
        // the manual's structural test read it.
        expect(actual.replace(/\r\n/g, '\n')).toBe(expected);
    });
});

describe('routeTarget', () => {
    it('knows every tab of the panel, the assistant included', () => {
        expect(routeTarget('warehouse/stock')).toEqual({
            path: '/panel/warehouse/stock',
            label: 'Склад › Залишки',
        });
        expect(routeTarget('assistant/chat')?.label).toBe('Асистент › Розмови');
    });

    it('refuses anything else: an unknown tab, an outside address, an object key', () => {
        expect(routeTarget('warehouse/nowhere')).toBeNull();
        expect(routeTarget('https://example.org/x')).toBeNull();
        expect(routeTarget('constructor')).toBeNull();
        expect(routeTarget('__proto__')).toBeNull();
    });
});

describe('assistantShown («ПМ-1a» D6)', () => {
    const status = (configured: boolean, canManage: boolean) => ({
        status: 'success',
        configured,
        can_manage: canManage,
        web_search: false,
        choices: {
            models: [{ id: 'claude-sonnet-5-5', name: 'Sonnet 5.5', levels: [] }],
            default: { model: 'claude-sonnet-5-5', effort: 'medium' },
        },
    });

    it('shows the section with a key to everybody holding the right', () => {
        expect(assistantShown(status(true, false), false)).toBe(true);
    });

    it('without a key, shows it only to whoever can set it up', () => {
        expect(assistantShown(status(false, true), false)).toBe(true);
        expect(assistantShown(status(false, false), false)).toBe(false);
    });

    it('keeps it while the status is on its way, and drops it when the status failed', () => {
        expect(assistantShown(undefined, false)).toBe(true);
        expect(assistantShown(undefined, true)).toBe(false);
    });

    it('takes only «Асистент» out of the open sections', () => {
        const sections = [{ path: 'system' }, { path: 'assistant' }] as unknown as OpenSection[];
        expect(withAssistant(sections, false).map((s) => s.path)).toEqual(['system']);
        expect(withAssistant(sections, true)).toHaveLength(2);
    });
});
