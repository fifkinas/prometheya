/**
 * The QR-auth client: the session id comes from a scanned QR code — from
 * outside the app — and must not be pasted into the URL raw.
 */

import { describe, expect, it, vi } from 'vitest';

import { api } from '@/api/client';
import { authApi } from '@/api/authService';

vi.mock('@/api/client', () => ({
    api: { get: vi.fn(() => Promise.resolve({ status: 'not_authorized' })) },
}));

describe('authApi.checkSession', () => {
    it('URL-encodes the session id from the QR code', async () => {
        await authApi.checkSession('весела/сесія?x=1');

        const [url] = vi.mocked(api.get).mock.calls[0]!;
        expect(url).toContain(`session_id=${encodeURIComponent('весела/сесія?x=1')}`);
        expect(url).not.toContain('?x=1&');
    });

    it('sends the position in a header, and nothing of it in the URL', async () => {
        vi.mocked(api.get).mockClear();

        await authApi.checkSession('code-1', { lat: 48.4935, lon: 35.0462, accuracy_m: 40 });

        const [url, options] = vi.mocked(api.get).mock.calls[0]!;
        expect(url).toBe('/api/v1/auth/check?session_id=code-1');
        expect(options).toEqual({ headers: { 'X-Geo': '48.493500,35.046200,40,ok' } });
    });

    it('sends no position with no scanned code', async () => {
        vi.mocked(api.get).mockClear();

        await authApi.checkSession(null);

        const [url, options] = vi.mocked(api.get).mock.calls[0]!;
        expect(url).toBe('/api/v1/auth/check');
        expect(options).toEqual({});
    });
});
