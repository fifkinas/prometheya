import { beforeEach, describe, expect, it, vi } from 'vitest';

import { api } from './client';
import { directorApi } from './director.api';

vi.mock('./client', () => ({
    api: {
        get: vi.fn(),
        post: vi.fn(),
        put: vi.fn(),
        delete: vi.fn(),
        download: vi.fn(),
    },
}));

vi.mock('@sentry/react', () => ({ captureMessage: vi.fn() }));

beforeEach(() => {
    vi.clearAllMocks();
});

/**
 * What kind of part a material is, and the one way to get it wrong.
 *
 * `PUT /warehouse/materials/{id}` reads an ABSENT `kind` as «leave it alone»
 * and an explicit null as «clear it». That asymmetry is deliberate on the
 * server — the tablet's modal sent name and unit only, and a plain default
 * would have erased the column on every rename — but it means the two mistakes
 * a caller can make here are opposite and both silent: omit the key and the
 * «Без виду» option can never be chosen, send null by default and a kind
 * disappears the next time anybody fixes a typo in a name.
 */
describe('writing a material', () => {
    it('sends the kind when one is chosen', () => {
        void directorApi.createMaterial('Нікель 0.15', 'м', 0, 'weld_strip');

        expect(api.post).toHaveBeenCalledWith('/api/v1/director/materials', {
            name: 'Нікель 0.15',
            unit: 'м',
            initial_stock: 0,
            kind: 'weld_strip',
        });
    });

    it('sends null rather than nothing when the material has no kind', () => {
        // The key has to be there. Everything the plant already holds has no
        // kind at all, and a material created without the key would be
        // indistinguishable on the wire from one whose kind was withheld.
        void directorApi.createMaterial('Дріт', 'м', 0, null);

        expect(api.post).toHaveBeenCalledWith(
            '/api/v1/director/materials',
            expect.objectContaining({ kind: null }),
        );
    });

    it('sends the kind on every edit, so «Без виду» can be chosen back', () => {
        void directorApi.updateMaterial(7, 'Конектор XT60', 'шт', null);

        expect(api.put).toHaveBeenCalledWith('/api/v1/director/materials/7', {
            name: 'Конектор XT60',
            unit: 'шт',
            kind: null,
        });
    });

    it('carries a changed kind through an edit', () => {
        void directorApi.updateMaterial(7, 'Конектор XT60', 'шт', 'connector');

        expect(api.put).toHaveBeenCalledWith(
            '/api/v1/director/materials/7',
            expect.objectContaining({ kind: 'connector' }),
        );
    });
});
