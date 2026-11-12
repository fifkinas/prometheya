/**
 * Screens with nobody standing in front of them.
 *
 * The production stations (batch «З», `/station/:code`) hold no personal
 * session at all: a kiosk cookie, a scanner and nobody signed in, and a
 * browser that restarts itself on the plant. Any curtain, gate or dialog that
 * expects a person to answer it is a stopped production line on these routes,
 * which is a far worse failure than whatever it was trying to prevent.
 *
 * Shared rather than repeated: three app-wide overlays now make the same
 * decision, and a fourth that forgot one of the paths would take a station off
 * its table code with no way back.
 *
 * Matched by whole path segment, not by string prefix (11.09.2026). A bare
 * `startsWith('/station')` would also have waved through a future `/stations`
 * or `/station-admin` — a signed-in manager's screen that would then skip the
 * session and password gates and reload itself under a half-filled form.
 */
// Both retired on 11.11.2026: `/tv`, the shop-floor display («Р-27b»), and
// `/tablet`, the wall kiosk («СК-9b») — each now a redirect to the login page
// in App.tsx, so neither needs waving through the gates any more.
export const UNATTENDED_ROUTES = ['/station'];

export const isUnattendedRoute = (pathname: string): boolean =>
    UNATTENDED_ROUTES.some((route) => pathname === route || pathname.startsWith(`${route}/`));
