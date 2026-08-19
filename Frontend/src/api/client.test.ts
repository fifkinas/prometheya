import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from 'vitest';

import { ApiError, api, setSessionExpiredHandler } from './client';

/**
 * The global 401 handler.
 *
 * A dead session used to be invisible: every panel kept its empty tables and
 * the person had no way to learn they had been signed out short of reloading
 * (owner report, 19.08.2026). The catch is that 401 is also an ordinary answer
 * on the login routes, and signing somebody out there would break the one flow
 * trying to sign them in.
 */
function answer(status: number, body: unknown = {}) {
    return vi.fn().mockResolvedValue({
        ok: status >= 200 && status < 300,
        status,
        json: () => Promise.resolve(body),
        blob: () => Promise.resolve(new Blob()),
    });
}

let onExpired: Mock<() => void>;

beforeEach(() => {
    onExpired = vi.fn<() => void>();
    setSessionExpiredHandler(onExpired);
});

afterEach(() => {
    setSessionExpiredHandler(null);
    vi.unstubAllGlobals();
});

describe('session death reporting', () => {
    it('reports a 401 on a route only a signed-in session can reach', async () => {
        vi.stubGlobal('fetch', answer(401, { detail: 'Недійсний токен' }));

        await expect(api.get('/api/v1/admin/workers')).rejects.toBeInstanceOf(ApiError);

        expect(onExpired).toHaveBeenCalledTimes(1);
    });

    it('stays quiet when the worker login rejects a stale QR code', async () => {
        vi.stubGlobal('fetch', answer(401, { detail: 'QR-код недійсний або застарів.' }));

        await expect(api.post('/api/v1/auth/login', {})).rejects.toBeInstanceOf(ApiError);

        expect(onExpired).not.toHaveBeenCalled();
    });

    it('stays quiet while the foreman is still proving who he is', async () => {
        vi.stubGlobal('fetch', answer(401, { detail: 'Невірний пароль' }));

        await expect(api.get('/api/v1/foreman/auth-status/abc')).rejects.toBeInstanceOf(ApiError);

        expect(onExpired).not.toHaveBeenCalled();
    });

    /**
     * 403 is «you may not», not «who are you» — the LAN gate and the permission
     * guards answer with it, and neither means the cookie died. Signing the
     * person out there would log the whole plant off the moment somebody opened
     * a screen their role does not cover.
     */
    it('leaves a 403 alone', async () => {
        vi.stubGlobal('fetch', answer(403, { detail: 'Недостатньо прав' }));

        await expect(api.get('/api/v1/admin/workers')).rejects.toBeInstanceOf(ApiError);

        expect(onExpired).not.toHaveBeenCalled();
    });

    it('reports a 401 from a report download too', async () => {
        vi.stubGlobal('fetch', answer(401, { detail: 'Час дії токена вичерпано' }));

        await expect(
            api.download('/api/v1/admin/export/workers', 'staff.xlsx'),
        ).rejects.toBeInstanceOf(ApiError);

        expect(onExpired).toHaveBeenCalledTimes(1);
    });

    it('does not fall over once the handler is gone', async () => {
        setSessionExpiredHandler(null);
        vi.stubGlobal('fetch', answer(401));

        await expect(api.get('/api/v1/admin/workers')).rejects.toBeInstanceOf(ApiError);
    });
});
