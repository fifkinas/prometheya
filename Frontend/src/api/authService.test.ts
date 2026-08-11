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
});
