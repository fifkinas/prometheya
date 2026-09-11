/**
 * Screens with nobody standing in front of them.
 *
 * The wall tablet holds no personal session at all — its identity is the kiosk
 * cookie and the WebSocket — and the shop-floor display runs for a whole shift
 * with no keyboard in the room. The production stations (batch «З»,
 * `/station/:code`) are the same kind of screen: a kiosk cookie, a scanner and
 * nobody signed in, and a Chromium that restarts itself on the plant. Any
 * curtain, gate or dialog that expects a person to answer it is a stopped
 * production line on these routes, which is a far worse failure than whatever
 * it was trying to prevent.
 *
 * Shared rather than repeated: three app-wide overlays now make the same
 * decision, and a fourth that forgot one of the paths would take the kiosk off
 * the QR screen with no way back.
 *
 * Matched by whole path segment, not by string prefix (11.09.2026). A bare
 * `startsWith('/station')` would also have waved through a future `/stations`
 * or `/station-admin` — a signed-in manager's screen that would then skip the
 * session and password gates and reload itself under a half-filled form.
 */
export const UNATTENDED_ROUTES = ['/tablet', '/tv', '/station'];

export const isUnattendedRoute = (pathname: string): boolean =>
    UNATTENDED_ROUTES.some((route) => pathname === route || pathname.startsWith(`${route}/`));
