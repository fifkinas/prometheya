import { describe, expect, it } from 'vitest';

import { isUnattendedRoute } from './unattendedRoutes';

describe('isUnattendedRoute', () => {
    it.each(['/station', '/station/weld_1', '/station/weld_1/', '/station/x'])(
        '%s has nobody in front of it',
        (pathname) => {
            expect(isUnattendedRoute(pathname)).toBe(true);
        },
    );

    it.each([
        '/stations',
        '/station-admin',
        '/tablet',
        '/tablets',
        '/',
        '/hr-dashboard',
        '/w/weld_1',
    ])('%s is a person’s screen', (pathname) => {
        // `/w/:code` is the worker's own phone, signed in: it keeps every gate.
        // `/tablet` is retired («СК-9b»): it redirects to the login page.
        expect(isUnattendedRoute(pathname)).toBe(false);
    });
});
