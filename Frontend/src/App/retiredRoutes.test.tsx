import { render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import App from './App';

/**
 * The retired screens («СК-9b» and «Р-27b», 11.11.2026), through the real
 * route table of App.tsx: an old bookmark to the wall kiosk `/tablet` or the
 * shop-floor display `/tv` lands on the login page, not on a blank one.
 *
 * The overlays outside <Routes> each ask the server something on mount; they
 * are not under test here, so they render nothing, and the login page is a
 * marker that says where the router took us.
 */
vi.mock('@/MobileAuth/MobileAuth.tsx', () => ({
    default: () => <p>login page</p>,
}));
vi.mock('./ViewAsBanner', () => ({ ViewAsBanner: () => null }));
vi.mock('./SessionExpiredGate', () => ({ SessionExpiredGate: () => null }));
vi.mock('./RoleChangeNotice', () => ({ RoleChangeNotice: () => null }));
vi.mock('./PasswordChangeGate', () => ({ PasswordChangeGate: () => null }));
vi.mock('./PromotionGate', () => ({ PromotionGate: () => null }));
vi.mock('@/features/people/ProfileDrawerProvider', () => ({
    ProfileDrawerProvider: () => null,
}));

afterEach(() => {
    window.history.pushState({}, '', '/');
});

describe('the retired screens', () => {
    it.each(['/tablet', '/tv'])('%s lands on the login page', async (path) => {
        window.history.pushState({}, '', path);
        render(<App />);

        expect(await screen.findByText('login page')).toBeInTheDocument();
        expect(window.location.pathname).toBe('/');
    });

    it('an unknown address is not dressed as the login page — there is no catch-all', async () => {
        window.history.pushState({}, '', '/tablets');
        render(<App />);

        // Give the lazy route a chance to resolve before asserting its absence.
        await new Promise((resolve) => setTimeout(resolve, 50));
        expect(screen.queryByText('login page')).not.toBeInTheDocument();
        expect(window.location.pathname).toBe('/tablets');
    });
});
