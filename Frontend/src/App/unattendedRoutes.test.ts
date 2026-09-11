import { describe, expect, it } from 'vitest';

import { isUnattendedRoute } from './unattendedRoutes';

describe('isUnattendedRoute', () => {
    it.each(['/tablet', '/tv', '/station', '/station/weld_1', '/station/weld_1/', '/tablet/x'])(
        '%s has nobody in front of it',
        (pathname) => {
            expect(isUnattendedRoute(pathname)).toBe(true);
        },
    );

    it.each(['/stations', '/station-admin', '/tvx', '/tablets', '/', '/hr-dashboard', '/w/weld_1'])(
        '%s is a person’s screen',
        (pathname) => {
            // `/w/:code` is the worker's own phone, signed in: it keeps every gate.
            expect(isUnattendedRoute(pathname)).toBe(false);
        },
    );
});
