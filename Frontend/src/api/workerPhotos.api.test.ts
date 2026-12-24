import { describe, expect, it } from 'vitest';

import { workerPhotoUrl } from './workerPhotos.api';

describe('workerPhotoUrl', () => {
    it('carries the version, which is what makes an immutable cache safe', () => {
        expect(workerPhotoUrl(7, 'thumb', 3)).toBe('/api/v1/workers/7/photo?size=thumb&v=3');
        expect(workerPhotoUrl(7, 'full', 4)).toBe('/api/v1/workers/7/photo?size=full&v=4');
    });

    it('answers with nothing at all for somebody who has no photograph', () => {
        // Undefined rather than a URL: Avatar takes that as «draw initials»,
        // and a request that would 404 is never made.
        expect(workerPhotoUrl(7, 'thumb', null)).toBeUndefined();
        expect(workerPhotoUrl(7, 'thumb', undefined)).toBeUndefined();
    });

    it('builds no address without a person: a masked sitter has no id («Ж-15c»)', () => {
        expect(workerPhotoUrl(null, 'thumb', 3)).toBeUndefined();
    });

    it('stays relative, so the browser sends the session cookie with it', () => {
        // An absolute VITE_API_BASE_URL would make this cross-origin in
        // development, and a cross-origin <img> carries no cookie — every face
        // would be initials there.
        expect(workerPhotoUrl(7, 'thumb', 1)?.startsWith('/api/')).toBe(true);
    });
});
