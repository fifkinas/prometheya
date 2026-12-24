// @vitest-environment node
import { readdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * The service worker never answers nginx's own static pages with the ERP.
 *
 * nginx serves a few folders beside the app (`/skaner`, `/planshet`,
 * `/kiosk/`). The worker's navigation fallback answers every address it does
 * not know with the app's index.html, so on a device that has the ERP
 * installed the tablet setup guide and the shell's APK opened the ERP instead
 * (24.12.2026). The list of addresses the worker must leave alone is in
 * `vite.config.ts`, the pages are in the two nginx files; this reads both, so
 * a page added to nginx alone fails here.
 */

const read = (name: string) => readFileSync(resolve(process.cwd(), name), 'utf8');

/** The first folder of every named location that nginx answers from its own disk. */
function staticFolders(conf: string): string[] {
    const blocks = conf.matchAll(
        /location\s+(?:(?:=|\^~)\s+)?\/([\w-]+)[^\s{]*\s*\{([^}]*(?:\{[^}]*\}[^}]*)*)\}/g,
    );
    return [...blocks]
        .filter(([, , body]) => /\b(?:root|alias)\s+\/usr\/share\/nginx\/html\b/.test(body ?? ''))
        .map(([, folder]) => folder ?? '');
}

/** The folders of `public/` with a page or a file of their own; the fonts are the app's. */
const publicFolders = readdirSync(resolve(process.cwd(), 'public'), { withFileTypes: true })
    .filter((entry) => entry.isDirectory() && entry.name !== 'fonts')
    .map((entry) => entry.name);

function denylist(): RegExp[] {
    const list = /navigateFallbackDenylist: \[([\s\S]*?)\n\s*\],/.exec(read('vite.config.ts'));
    const body = list?.[1] ?? '';
    return [...body.matchAll(/^\s*\/(.+)\/,\s*$/gm)].map(([, source]) => new RegExp(source ?? ''));
}

const folders = [
    ...new Set([
        ...staticFolders(read('nginx.conf')),
        ...staticFolders(read('nginx-ssl.conf')),
        ...publicFolders,
    ]),
];

describe('static pages beside the app', () => {
    it('sees a location however it is written', () => {
        const at = (line: string) => staticFolders(`${line} {\n  root /usr/share/nginx/html;\n}\n`);
        expect(at('location /guide/')).toEqual(['guide']);
        expect(at('location = /guide-2')).toEqual(['guide-2']);
        expect(at('location ^~ /guide/deep/')).toEqual(['guide']);
        expect(at('location /')).toEqual([]);
    });

    it('reads the folders and the list it compares', () => {
        expect(folders).toEqual(expect.arrayContaining(['kiosk', 'planshet', 'skaner']));
        expect(denylist().length).toBeGreaterThanOrEqual(5);
    });

    it.each(folders)('/%s is left to nginx by the service worker', (folder) => {
        const left = (url: string) => denylist().some((rule) => rule.test(url));
        // Workbox tests the path together with the query.
        for (const url of [`/${folder}`, `/${folder}/`, `/${folder}/file.apk`, `/${folder}?a=1`]) {
            expect(left(url), url).toBe(true);
        }
        expect(left(`/${folder}x`)).toBe(false);
    });

    it('the pages of the app stay with the worker', () => {
        for (const url of ['/', '/station/a1_1', '/director', '/hr-dashboard']) {
            expect(
                denylist().some((rule) => rule.test(url)),
                url,
            ).toBe(false);
        }
    });
});
